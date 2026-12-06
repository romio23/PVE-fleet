"""Een VM of container verhuizen naar een ander cluster (of een andere losse server).

Volgorde (alles in één taak, te volgen op de pagina Terugzetten):
  1. de gast op de bron netjes afsluiten (was hij al uit, dan slaat dit over),
  2. een back-up maken op een opslag die het doel ook kan zien (dezelfde NFS/SMB-share of Proxmox Backup Server),
  3. die back-up op het doel terugzetten als nieuwe VM/CT (nooit 'force': een bestaand ID wordt nooit overschreven),
  4. de bridge/VLAN aanpassen (als gevraagd) en de nieuwe VM/CT starten,
  5. de bron blijft GESTOPT staan (en start niet meer vanzelf als hij 'start bij opstarten' had); verwijderen doe je zelf.

Gaat er iets mis vóórdat het terugzetten gelukt is, dan wordt de bron weer gestart als hij draaide. Na een gelukt
terugzetten wordt de bron nooit meer gestart: twee kopieën met hetzelfde IP-adres en MAC zijn erger dan een stilstaande VM.

Rechten: op de bron VM.PowerMgmt, VM.Backup en Datastore.AllocateSpace (hebben de gewone acties al); op het doel dezelfde
rol als voor Terugzetten (FleetRestore).
"""
import logging
import threading
import time

from flask import Blueprint, current_app, g, jsonify, request

from . import restore as R
from .pve import PveError, q

log = logging.getLogger(__name__)
bp = Blueprint("migrate", __name__)

SOURCE_PRIVS = ("VM.PowerMgmt", "VM.Backup", "Datastore.AllocateSpace")
TARGET_PRIVS = ("VM.Allocate", "Datastore.AllocateSpace")
SHUTDOWN_TIMEOUT = 180      # seconden die de gast krijgt om zelf af te sluiten; daarna wordt hij geforceerd gestopt


def col():
    return current_app.extensions["collector"]


def _find_guest(server, vmid, kind=None):
    grp = col().group(server)
    if not grp:
        return None, None
    for x in grp.get("guests") or []:
        if x["vmid"] == vmid and (not kind or x["type"] == kind):
            return grp, x
    return grp, None


def missing_privs(c, needed):
    """Welke van deze rechten mist het token? [] als alles er is, of als Proxmox het niet laat zien (dan wordt het gewoon geprobeerd)."""
    try:
        perms = c.get("/access/permissions") or {}
    except PveError:
        return []
    have = set()
    for path, privs in perms.items():
        if isinstance(privs, dict):
            have.update(k for k, v in privs.items() if v)
    if not have:
        return []
    return [p for p in needed if p not in have]


def ha_managed(c, kind, vmid):
    """Staat deze gast onder High Availability? Dan zou Proxmox hem meteen weer starten op de bron."""
    sid = "{}:{}".format("ct" if kind == "lxc" else "vm", vmid)
    try:
        rows = c.get("/cluster/ha/resources") or []
    except PveError:
        return False
    return any(isinstance(r, dict) and r.get("sid") == sid for r in rows)


def visible_on_target(sc, snode, bstorage, tc, tgrp, tnode):
    """Ziet het doel dezelfde back-ups als de bron op deze opslag? True / False, of None als dat niet te zien is (opslag leeg)."""
    try:
        mine = {R.rel_volid(it.get("volid")) for it in R._items(sc, snode, bstorage)}
    except PveError:
        return None
    if not mine:
        return None
    theirs = set()
    for n, st, _row in R._backup_storages(tgrp, tnode):
        try:
            theirs.update(R.rel_volid(it.get("volid")) for it in R._items(tc, n, st))
        except PveError:
            continue
    return bool(mine & theirs)


# ------------------------------------------------------------------ voorbereiding voor het venster
@bp.get("/api/migrate/prepare")
def api_prepare():
    R._admin()
    server, tgt, tnode = request.args.get("server", ""), request.args.get("target", ""), request.args.get("node", "")
    vmid = request.args.get("vmid", "")
    if not vmid.isdigit():
        return jsonify({"error": "onbekend ID"}), 400
    vmid = int(vmid)
    kind = request.args.get("type")
    sgrp, guest = _find_guest(server, vmid, kind if kind in ("lxc", "qemu") else None)
    sc = col().client(server)
    if not guest or not sc:
        return jsonify({"error": "VM/CT niet gevonden"}), 404
    kind = guest["type"]
    if tgt == server:
        return jsonify({"error": "Kies een ander cluster of een andere server; binnen één cluster gebruik je Migreren."}), 400
    tc, tgrp = R._group(tgt)
    if not tgrp.get("reachable") or tnode not in R._online_nodes(tgrp):
        return jsonify({"error": "De node {} is niet online".format(tnode)}), 400
    out = {"guest": {"name": guest["name"], "node": guest["node"], "status": guest["status"], "type": kind, "vmid": vmid},
           "ha": ha_managed(sc, kind, vmid), "config": None, "config_error": None}
    try:
        conf = sc.get("/nodes/{}/{}/{}/config".format(q(guest["node"]), kind, vmid)) or {}
        out["config"] = R.summarize(conf, kind)
        out["onboot"] = bool(int(conf.get("onboot") or 0))
        out["template"] = bool(int(conf.get("template") or 0))
    except (PveError, ValueError, TypeError) as e:
        out["config_error"] = str(e)[:300]
    # back-upopslag op de bron: bij voorkeur een netwerkopslag (NFS/SMB/PBS), want die kan het doel ook zien
    bst, futs = [], []
    for n, st, row in R._backup_storages(sgrp, guest["node"]):
        net = row.get("type") in R.NET_TYPES or row.get("type") == "pbs"
        bst.append({"name": st, "type": row.get("type"), "network": net, "shared": bool(row.get("shared")),
                    "free": (row.get("total") or 0) - (row.get("used") or 0), "visible": None})
        if net:
            futs.append((bst[-1], R._pool.submit(visible_on_target, sc, n, st, tc, tgrp, tnode)))
    for item, f in futs:
        try:
            item["visible"] = f.result(timeout=60)
        except Exception:  # noqa: BLE001 - PBS kan traag zijn
            item["visible"] = None
    bst.sort(key=lambda s: (s["visible"] is not True, not s["network"], -s["free"]))
    out["backup_storages"] = bst
    try:
        nets = tc.get("/nodes/{}/network".format(q(tnode)), {"type": "any_bridge"}) or []
        out["bridges"] = sorted({n["iface"] for n in nets if n.get("type") in ("bridge", "OVSBridge") or n.get("iface", "").startswith("vmbr")})
    except PveError as e:
        out["bridges"], out["bridges_error"] = None, str(e)[:200]
    need = "rootdir" if kind == "lxc" else "images"
    seen, stores = set(), []
    for s in tgrp.get("storage") or []:
        if s["node"] != tnode or s.get("status") != "available" or need not in (s.get("content") or "") or s["name"] in seen:
            continue
        seen.add(s["name"])
        stores.append({"name": s["name"], "type": s["type"], "shared": bool(s["shared"]), "free": (s.get("total") or 0) - (s.get("used") or 0)})
    out["storages"] = sorted(stores, key=lambda s: -s["free"])
    try:
        out["nextid"] = int(tc.get("/cluster/nextid"))
    except (PveError, TypeError, ValueError):
        used = {x["vmid"] for x in tgrp["guests"]}
        out["nextid"] = next(i for i in range(100, 100000) if i not in used)
    out["used_ids"] = {str(x["vmid"]): x["name"] for x in tgrp["guests"]}
    return jsonify(out)


# ------------------------------------------------------------------ de taak
def _step(job, state):
    job["state"] = state


def _power(c, node, kind, vmid, action, job, what):
    data = {"timeout": SHUTDOWN_TIMEOUT, "forceStop": 1} if action == "shutdown" else None
    up = c.post("/nodes/{}/{}/{}/status/{}".format(q(node), kind, vmid, action), data)
    if isinstance(up, str) and up.startswith("UPID"):
        ok, lines = R._wait_task(c, node, up, job, what)
        if not ok:
            raise PveError(lines[-1] if lines else "mislukt")


def _newest_new(items, before):
    new = [it for it in items if it.get("volid") not in before]
    new.sort(key=lambda it: it.get("ctime") or 0, reverse=True)
    return new[0]["volid"] if new else None


def _run(job, sc, tc, collector, plan):
    """Draait op de achtergrond; zie de volgorde bovenaan dit bestand."""
    snode, tnode, kind, svmid, vmid = plan["snode"], job["node"], job["type"], plan["svmid"], job["vmid"]
    label = "CT" if kind == "lxc" else "VM"
    stopped_by_us = False
    restored = False

    def restart_source():
        if not stopped_by_us:
            return ""
        try:
            _power(sc, snode, kind, svmid, "start", job, "Bron weer starten")
            return " De bron is weer gestart."
        except PveError as e:
            return " De bron kon niet automatisch weer gestart worden ({}); start hem zelf.".format(str(e)[:120])

    try:
        # 1. afsluiten
        if plan["was_running"]:
            _step(job, "stopping")
            try:
                _power(sc, snode, kind, svmid, "shutdown", job, "Afsluiten")
            except PveError as e:
                R._end(job, "error", "De {} op de bron kon niet worden afgesloten: {}. Er is niets veranderd.".format(label, str(e)[:200]),
                       "migrate_done")
                return
            stopped_by_us = True
        # 2. back-up
        _step(job, "backup")
        bst = plan["backup_storage"]
        try:
            before = {it.get("volid") for it in R._items(sc, snode, bst, svmid)}
            up = sc.post("/nodes/{}/vzdump".format(q(snode)), {"vmid": svmid, "storage": bst, "mode": "stop", "compress": "zstd"})
            ok, lines = R._wait_task(sc, snode, up, job, "Back-up maken")
            if not ok:
                raise PveError(next((ln for ln in reversed(lines) if "error" in ln.lower() or "fail" in ln.lower()), lines[-1] if lines else "mislukt"))
            src_volid = _newest_new(R._items(sc, snode, bst, svmid), before)
            if not src_volid:
                raise PveError("de nieuwe back-up is niet teruggevonden op de opslag")
        except PveError as e:
            R._end(job, "error", "Back-up op de bron mislukt: {}.{}".format(str(e).replace("TASK ERROR: ", "")[:200], restart_source()), "migrate_done")
            return
        job["volid"] = src_volid
        # 3. terugzetten
        _step(job, "restoring")
        tgrp = collector.group(job["server"])
        volid = R.find_on_node(tc, tgrp, tnode, src_volid, svmid)
        if not volid:
            R._end(job, "error", "{} kan de nieuwe back-up niet zien. Zet dezelfde back-upopslag ({}) op dat cluster (Datacenter › Opslag › Toevoegen, "
                                 "met inhoud 'VZDump back-upbestand') en probeer het opnieuw. De back-up staat nog op de opslag.{}"
                   .format(tnode, bst, restart_source()), "migrate_done")
            return
        data = {"vmid": vmid, "storage": job["storage"], "start": 0}
        data.update({"ostemplate": volid, "restore": 1} if kind == "lxc" else {"archive": volid})
        if plan["unique"]:
            data["unique"] = 1
        try:
            up = tc.post("/nodes/{}/{}".format(q(tnode), kind), data)
            if not isinstance(up, str) or not up.startswith("UPID"):
                raise PveError("Proxmox gaf geen taak terug")
            job["upid"] = up
            ok, lines = R._wait_task(tc, tnode, up, job, "Terugzetten")
            if not ok:
                raise PveError(next((ln for ln in reversed(lines) if "error" in ln.lower() or "fail" in ln.lower()), lines[-1] if lines else "mislukt"))
        except PveError as e:
            R._end(job, "error", "Terugzetten op het doel mislukt: {}. De back-up staat nog op de opslag.{}".format(
                str(e).replace("TASK ERROR: ", "")[:200], restart_source()), "migrate_done")
            return
        restored = True
        base = "/nodes/{}/{}/{}".format(q(tnode), kind, vmid)
        left = "De {} op de bron blijft gestopt.".format(label)
        # 4. netwerk
        if job["nets"]:
            _step(job, "network")
            try:
                conf = tc.get(base + "/config") or {}
                changes = {k: R.edit_net(conf[k], s.get("bridge"), s.get("tag")) for k, s in job["nets"].items() if conf.get(k)}
                if changes:
                    res = tc.put(base + "/config", changes)
                    if isinstance(res, str) and res.startswith("UPID"):
                        ok2, l2 = R._wait_task(tc, tnode, res, job, "Netwerk instellen")
                        if not ok2:
                            raise PveError(l2[-1] if l2 else "mislukt")
            except PveError as e:
                R._end(job, "warn", "Teruggezet als {} {}, maar het netwerk is NIET aangepast ({}). Hij is niet gestart. {}".format(
                    label, vmid, str(e)[:200], left), "migrate_done")
                return
        # 5. starten
        if job["start"]:
            _step(job, "starting")
            try:
                _power(tc, tnode, kind, vmid, "start", job, "Starten")
            except PveError as e:
                R._end(job, "warn", "Teruggezet als {} {}, maar starten lukte niet: {}. {}".format(label, vmid, str(e)[:200], left), "migrate_done")
                return
        # 6. de bron mag niet vanzelf weer opstarten
        note = ""
        if plan["onboot"] and plan["disable_onboot"]:
            try:
                sc.put("/nodes/{}/{}/{}/config".format(q(snode), kind, svmid), {"onboot": 0})
                note = " 'Start bij opstarten' is op de bron uitgezet."
            except PveError as e:
                note = " Zet 'Start bij opstarten' op de bron zelf uit ({}).".format(str(e)[:80])
        R._end(job, "done", "{} {} is verhuisd{}{}. {}{}{}".format(
            label, vmid, ", netwerk aangepast" if job["nets"] else "", ", gestart" if job["start"] else "", left, note,
            R.WARN_NOTE if job.get("warnings") else ""), "migrate_done")
    except Exception as e:  # noqa: BLE001 - een achtergrondtaak mag nooit stil sterven
        log.exception("migrate")
        R._end(job, "warn" if restored else "error", "Onverwachte fout: {}.{}".format(e, "" if restored else restart_source()), "migrate_done")
    finally:
        for s in {job["server"], job["from_server"]}:
            try:
                collector.refresh(s)
            except Exception:  # noqa: BLE001
                log.exception("refresh na verhuizen")


@bp.post("/api/migrate/start")
def api_start():
    R._admin()
    body = request.get_json(silent=True) or {}
    server, tgt, tnode = body.get("server") or "", body.get("target") or "", body.get("node") or ""
    try:
        svmid = int(body.get("vmid"))
        vmid = int(body.get("new_vmid"))
        if not 100 <= vmid <= 999999999:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "Kies een geldig ID (een getal vanaf 100)"}), 400
    kind = body.get("type")
    sgrp, guest = _find_guest(server, svmid, kind if kind in ("lxc", "qemu") else None)
    sc = col().client(server)
    if not guest or not sc or not sgrp.get("reachable"):
        return jsonify({"error": "VM/CT niet gevonden of de bron is niet bereikbaar"}), 404
    kind = guest["type"]
    if tgt == server:
        return jsonify({"error": "Kies een ander cluster of een andere server; binnen één cluster gebruik je Migreren."}), 400
    tc, tgrp = R._group(tgt)
    if not tgrp.get("reachable") or tnode not in R._online_nodes(tgrp):
        return jsonify({"error": "De node {} is niet online".format(tnode)}), 400
    snode = guest["node"]
    if snode not in R._online_nodes(sgrp):
        return jsonify({"error": "De node {} van de bron is niet online".format(snode)}), 400
    if guest.get("template"):
        return jsonify({"error": "Een template verhuis je niet; zet hem terug uit een back-up."}), 400
    if any(j.get("migrate") and j["from_server"] == server and j["from_vmid"] == svmid and j["state"] in ACTIVE for j in R.jobs_snapshot()):
        return jsonify({"error": "Deze VM/CT wordt al verhuisd"}), 409
    if ha_managed(sc, kind, svmid):
        return jsonify({"error": "Deze {} staat onder High Availability. Haal hem eerst uit HA (Datacenter › HA), anders start Proxmox hem op de bron "
                                 "meteen weer op.".format("CT" if kind == "lxc" else "VM")}), 409
    used = next((x for x in tgrp["guests"] if x["vmid"] == vmid), None)
    if used:
        return jsonify({"error": "ID {} is al in gebruik op {} ({}). PVE Fleet overschrijft nooit een bestaande VM of container; "
                                 "kies een ander ID.".format(vmid, tgrp["name"], used["name"])}), 409
    storage = str(body.get("storage") or "")
    need = "rootdir" if kind == "lxc" else "images"
    ok_st = {s["name"] for s in tgrp.get("storage") or [] if s["node"] == tnode and s.get("status") == "available" and need in (s.get("content") or "")}
    if not R.STORAGE_RE.match(storage) or storage not in ok_st:
        return jsonify({"error": "Kies een opslag op {} voor de schijven".format(tnode)}), 400
    bst = str(body.get("backup_storage") or "")
    if bst not in {st for _n, st, _row in R._backup_storages(sgrp, snode)}:
        return jsonify({"error": "Kies een back-upopslag op {} (bron)".format(snode)}), 400
    nets = {}
    try:
        bridges = None
        if any((v or {}).get("bridge") for v in (body.get("nets") or {}).values()):
            try:
                lst = tc.get("/nodes/{}/network".format(q(tnode)), {"type": "any_bridge"}) or []
                bridges = {n["iface"] for n in lst if n.get("type") in ("bridge", "OVSBridge") or n.get("iface", "").startswith("vmbr")}
            except PveError:
                bridges = None
        for key, spec in (body.get("nets") or {}).items():
            if not R.NET_KEY_RE.match(key) or not isinstance(spec, dict):
                continue
            br = str(spec.get("bridge") or "").strip()
            if br and (not R.BRIDGE_RE.match(br) or (bridges is not None and br not in bridges)):
                return jsonify({"error": "De bridge '{}' bestaat niet op {}".format(br, tnode)}), 400
            tag = R._clean_tag(spec.get("tag"))
            if br or tag is not None:
                nets[key] = {"bridge": br or None, "tag": tag}
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    # rechten vooraf controleren, zodat de gast niet nodeloos uit gaat
    ms = missing_privs(sc, SOURCE_PRIVS)
    if ms:
        return jsonify({"error": "Het API-token van {} mist rechten voor het verhuizen: {}. Geef het token die rechten (zie Servers & verbinding › "
                                 "Verbinding testen) en probeer het opnieuw. Er is niets veranderd.".format(sgrp["name"], ", ".join(ms))}), 403
    mt = missing_privs(tc, TARGET_PRIVS)
    if mt:
        return jsonify({"error": "Het API-token van {} mist rechten om terug te zetten: {}. Plak de commando's hieronder één keer in de shell van een "
                                 "node van dat cluster. Er is niets veranderd.".format(tgrp["name"], ", ".join(mt)),
                        "commands": R._restore_cmds(tgt)}), 403
    onboot = False
    try:
        conf = sc.get("/nodes/{}/{}/{}/config".format(q(snode), kind, svmid)) or {}
        onboot = bool(int(conf.get("onboot") or 0))
    except (PveError, ValueError, TypeError):
        pass
    plan = {"snode": snode, "svmid": svmid, "was_running": guest["status"] == "running", "backup_storage": bst,
            "unique": bool(body.get("unique")), "onboot": onboot, "disable_onboot": body.get("disable_onboot", True) is not False}
    label = "Verhuizen van {} {} ({}) naar {}".format("CT" if kind == "lxc" else "VM", svmid, guest["name"], tgrp["name"])
    job = {"id": "m{:x}".format(int(time.time() * 1000)), "server": tgt, "name": guest["name"], "node": tnode, "type": kind, "vmid": vmid,
           "src_vmid": svmid, "state": "stopping" if plan["was_running"] else "backup", "message": "", "started": int(time.time()), "ended": None,
           "upid": None, "volid": None, "storage": storage, "start": bool(body.get("start", True)), "nets": nets, "who": g.who,
           "migrate": True, "from_server": server, "from_node": snode, "from_vmid": svmid}
    R.add_job(job)
    try:
        from .actions import audit
        audit({"who": g.who, "action": "migrate", "server": server, "node": snode, "vmid": svmid, "label": label, "ok": True})
    except Exception:  # noqa: BLE001
        log.exception("audit")
    threading.Thread(target=_run, args=(job, sc, tc, col(), plan), name="migrate-" + job["id"], daemon=True).start()
    return jsonify({"ok": True, "job": job["id"], "server": tgt, "node": tnode, "label": label, "message": label + " gestart"})


ACTIVE = ("stopping", "backup", "restoring", "network", "starting")
