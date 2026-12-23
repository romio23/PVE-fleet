"""Installatie-check: per server en per node wat er klaar staat en wat nog ontbreekt.

Alles wat al bestond, op één plek bij elkaar, met bij elk punt dat niet klopt de stap om het te herstellen:

  per server   verbinding · rechten van het token (bekijken, acties, console en shell) · optionele rechten
  per node     SSH (hostsleutel vertrouwd, sleutel van PVE Fleet op de node) · snapshots in containers · back-upopslag

Alleen voor de beheerder. De SSH-controle maakt verbinding met de node en sluit die meteen weer, zonder iets uit te voeren.
Een onbekende hostsleutel wordt, net als overal, nooit vanzelf vertrouwd: de vingerafdruk wordt getoond en de beheerder beslist.

Opslagtypes: of een container-schijf een snapshot kan krijgen hangt van het type opslag af (zfspool, lvmthin, rbd en btrfs
kunnen het; gewone lvm en mappen niet). Dat is een inschatting op grond van het type, geen test op de opslag zelf.
"""
import logging
import os
import time

from flask import Blueprint, abort, current_app, g, jsonify, request

from . import servers_api
from .pve import PveError

log = logging.getLogger(__name__)
bp = Blueprint("setupcheck", __name__)

SNAP_CT = {"zfspool", "lvmthin", "rbd", "btrfs"}                 # container-schijven die snapshots kunnen krijgen
REMOTE = {"nfs", "cifs", "pbs", "cephfs", "glusterfs", "iscsi"}   # opslag buiten de server zelf
SSH_PROBE_TIMEOUT = 8


def _row(rid, level, title, detail="", action=None):
    r = {"id": rid, "level": level, "title": title, "detail": detail}
    if action:
        r["action"] = action
    return r


def _command(text, label="Kopieer commando", where=None):
    return {"kind": "command", "text": text, "label": label, "where": where}


# ------------------------------------------------------------------ per server
def server_rows(col, name):
    grp = col.group(name) or {}
    c = col.client(name)
    rows = []
    if not c or not grp:
        return [_row("connect", "crit", "Verbinding met Proxmox", "Deze server is niet bekend of nog niet gelezen.")]
    if not grp.get("reachable"):
        rows.append(_row("connect", "crit", "Verbinding met Proxmox", grp.get("error") or "Niet bereikbaar.",
                         {"kind": "info", "text": "Controleer het IP-adres, poort 8006 en of de server aan staat. Zie Servers & verbinding."}))
        return rows
    online = sum(1 for n in grp.get("nodes", []) if n.get("status") == "online")
    total = len(grp.get("nodes", []))
    kind = "cluster" if grp.get("kind") == "cluster" else "losse node"
    rows.append(_row("connect", "ok", "Verbinding met Proxmox", "Bereikbaar, {} ({}/{} nodes online)".format(kind, online, total)))
    srv = next((s for s in col.cfg.get("servers", []) if s.get("name") == name), {}) or {}
    token_id = srv.get("token_id") or "dashboard@pve!fleet"
    version = None
    try:
        version = (c.get("/version") or {}).get("version")
    except PveError:
        pass
    p = servers_api.check_permissions(c, token_id, version)
    if p.get("perms") is None:
        rows.append(_row("perms", "warn", "Rechten van het token", p.get("perms_error") or "Kon de rechten niet lezen."))
        return rows
    by = {x["key"]: x for x in p["perms"]}
    view = by.get("view") or {}
    rows.append(_row("view", "ok" if view.get("ok") else "crit", "Rechten om te bekijken",
                     "PVEAuditor" if view.get("ok") else "Ontbreekt: " + ", ".join(view.get("missing") or []),
                     None if view.get("ok") else _command(p.get("commands") or "", where="node")))
    act_keys = ("power", "snapshot", "rollback", "backup", "migrate", "node_power")
    act_missing = sorted({m for k in act_keys for m in (by.get(k) or {}).get("missing", [])})
    rows.append(_row("actions", "ok" if not act_missing else "warn", "Rechten voor acties",
                     "Starten, stoppen, snapshots, back-up nu, migreren" if not act_missing else "Ontbreekt: " + ", ".join(act_missing),
                     None if not act_missing else _command(p.get("commands") or "", where="node")))
    con_missing = sorted({m for k in ("console", "shell") for m in (by.get(k) or {}).get("missing", [])})
    rows.append(_row("console", "ok" if not con_missing else "warn", "Recht voor de console en shell",
                     "VM.Console en Sys.Console" if not con_missing else "Ontbreekt: " + ", ".join(con_missing),
                     None if not con_missing else _command(p.get("commands") or "", where="node")))
    opt = [x for x in p["perms"] if x.get("optional") and not x.get("ok")]
    if opt:
        rows.append(_row("optional", "info", "Optionele rechten",
                         "Zonder deze rechten werkt alles, behalve: " + "; ".join(x["label"].replace(" (optioneel)", "") for x in opt),
                         _command(p.get("optional_commands") or "", where="node")))
    else:
        rows.append(_row("optional", "ok", "Optionele rechten", "Updates lezen, back-upjobs, terugzetten en updates in VM's"))
    return rows


# ------------------------------------------------------------------ SSH
def probe_ssh(store, host, port, user):
    """Maakt verbinding met de node en sluit weer. Geeft {"state": ok|hostkey_unknown|hostkey_changed|key_missing|unreachable, ...}."""
    import paramiko
    from . import guestupdates, sshtrust
    priv, _ = guestupdates.ensure_key(store)
    kh = os.path.join(store.ssh_dir, "known_hosts")
    if not os.path.exists(kh):
        open(kh, "a").close()
    cl = paramiko.SSHClient()
    cl.load_host_keys(kh)
    cl.set_missing_host_key_policy(sshtrust.RefusePolicy())
    try:
        cl.connect(host, port=port, username=user, pkey=paramiko.Ed25519Key.from_private_key_file(priv), timeout=SSH_PROBE_TIMEOUT,
                   banner_timeout=10, auth_timeout=10, allow_agent=False, look_for_keys=False)
        return {"state": "ok"}
    except sshtrust.HostKeyUnknown:
        names = (host, "[{}]:{}".format(host, port))
        hit = next((p for p in sshtrust.pending() if p["host"] in names), None)
        return {"state": "hostkey_unknown", "host": hit["host"] if hit else host, "fp": hit["fp"] if hit else None}
    except paramiko.BadHostKeyException:
        return {"state": "hostkey_changed"}
    except paramiko.AuthenticationException:
        return {"state": "key_missing"}
    except (paramiko.SSHException, OSError) as e:
        return {"state": "unreachable", "error": str(e)[:160]}
    finally:
        cl.close()


DEMO_SSH = {"pve-02": "key_missing", "pve-lab-02": "hostkey_unknown"}


def ssh_row(col, store, server, node):
    from . import guestupdates
    c = col.client(server)
    grp = col.group(server) or {}
    n = next((x for x in grp.get("nodes", []) if x["name"] == node), None)
    if not n or n.get("status") != "online":
        return _row("ssh", "info", "SSH voor updates in containers en apps", "De node is offline; niet gecontroleerd.")
    st = store.settings(server)
    host, port, user = n.get("ip") or c.active_host, int(st.get("port") or 22), st.get("user") or "root"
    if col.cfg.get("demo"):
        res = {"state": DEMO_SSH.get(node, "ok")}
        if res["state"] == "hostkey_unknown":
            res.update({"host": host, "fp": "SHA256:" + "DemoDemoDemoDemoDemoDemoDemoDemoDemoDemo000"})
    else:
        try:
            res = probe_ssh(store, host, port, user)
        except Exception as e:  # noqa: BLE001  een controle mag nooit de pagina breken
            log.warning("SSH-controle %s/%s: %s", server, node, e)
            res = {"state": "unreachable", "error": str(e)[:160]}
    title = "SSH voor updates in containers en apps"
    s = res["state"]
    if s == "ok":
        return _row("ssh", "ok", title, "Hostsleutel vertrouwd en de sleutel van PVE Fleet wordt geaccepteerd")
    if s == "hostkey_unknown":
        return _row("ssh", "warn", "SSH-hostsleutel vertrouwd", "Nog niet vertrouwd. Vergelijk de vingerafdruk met die van de node, en vertrouw hem alleen als ze gelijk zijn.",
                    {"kind": "trust", "host": res.get("host"), "fp": res.get("fp"),
                     "verify": "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"})
    if s == "hostkey_changed":
        return _row("ssh", "crit", "SSH-hostsleutel vertrouwd",
                    "De hostsleutel is veranderd sinds hij werd vertrouwd. Is de node opnieuw geïnstalleerd? Zo niet, laat dit dan eerst onderzoeken.",
                    {"kind": "info", "text": "Verwijder bij een bewuste herinstallatie de regel voor {} uit data/ssh/known_hosts en vertrouw de nieuwe sleutel.".format(host)})
    if s == "key_missing":
        _, pub = guestupdates.ensure_key(store)
        return _row("ssh", "warn", "Sleutel van PVE Fleet op de node", "De node weigert de sleutel van PVE Fleet. Hij staat er nog niet.",
                    _command(guestupdates.setup_command(pub), where="shell"))
    return _row("ssh", "warn", title, "Geen SSH-verbinding naar {}:{} ({}).".format(host, port, res.get("error") or "onbekende fout"),
                {"kind": "info", "text": "Controleer of SSH op de node bereikbaar is vanaf PVE Fleet (poort {}).".format(port)})


# ------------------------------------------------------------------ opslag
def storage_rows(col, server, node):
    grp = col.group(server) or {}
    mine = [s for s in grp.get("storage", []) if s.get("node") == node and s.get("status") != "unknown"]
    rows = []
    ct = {s["name"]: s for s in mine if "rootdir" in (s.get("content") or "").split(",")}
    if not ct:
        rows.append(_row("snap", "info", "Snapshots in containers", "Geen opslag voor container-schijven gevonden op deze node."))
    else:
        ok = sorted(n for n, s in ct.items() if s.get("type") in SNAP_CT)
        no = sorted(n for n, s in ct.items() if s.get("type") not in SNAP_CT)
        types = ", ".join("{} ({})".format(n, ct[n].get("type") or "?") for n in no)
        if not no:
            rows.append(_row("snap", "ok", "Snapshots in containers", "Opslag: " + ", ".join(ok)))
        elif not ok:
            rows.append(_row("snap", "crit", "Snapshots in containers",
                             "Deze opslag kan voor containers waarschijnlijk geen snapshots maken: " + types + ".",
                             {"kind": "info", "text": "Zet bij het bijwerken van containers de optie 'Eerst een snapshot maken' uit en maak vóór een update een back-up "
                                                       "naar een andere plek. Dit is een inschatting op grond van het type opslag."}))
        else:
            rows.append(_row("snap", "warn", "Snapshots in containers",
                             "Werkt op " + ", ".join(ok) + ", maar waarschijnlijk niet op " + types + ".",
                             {"kind": "info", "text": "Containers op de tweede soort opslag kunnen geen snapshot krijgen. Zet de snapshot-optie bij die containers uit."}))
    bk = {s["name"]: s for s in mine if "backup" in (s.get("content") or "").split(",")}
    if not bk:
        rows.append(_row("backup", "crit", "Back-upopslag", "Er is geen opslag voor back-ups ingesteld.",
                         {"kind": "info", "text": "Voeg in Proxmox onder Datacenter › Storage een opslag met inhoud 'VZDump backup file' toe."}))
    else:
        remote = sorted(n for n, s in bk.items() if s.get("type") in REMOTE or s.get("shared"))
        if remote:
            rows.append(_row("backup", "ok", "Back-upopslag buiten de server", "Opslag: " + ", ".join(remote)))
        else:
            rows.append(_row("backup", "warn", "Back-upopslag buiten de server",
                             "Alle back-ups staan op deze server zelf (" + ", ".join(sorted(bk)) + "). Valt de server of de schijf uit, dan zijn ook de back-ups weg.",
                             {"kind": "info", "text": "Zet een tweede back-upopslag op een andere machine, bijvoorbeeld NFS of Proxmox Backup Server."}))
    return rows


def deploy_row(app, col, server, node):
    """Versie van het script van 'APPS & DOCKER' (pagina Apps) op deze node; een ander script dan dat van de updatecontrole."""
    from . import appdeploy
    title = "Script APPS & DOCKER"
    grp = col.group(server) or {}
    n = next((x for x in grp.get("nodes", []) if x["name"] == node), None)
    if not n or n.get("status") != "online":
        return _row("deploy", "info", title, "De node is offline; niet gecontroleerd.")
    if col.cfg.get("demo"):
        return _row("deploy", "ok", title, "Versie {} (actueel)".format(appdeploy.SCRIPT_VERSION))
    store = app.extensions["appdeploy"]

    def paste(level, detail):
        _, pub = appdeploy.ensure_key(store)
        return _row("deploy", level, title, detail, _command(appdeploy.setup_command(pub), where="shell"))
    try:
        port, user = appdeploy._ssh_opts(app, server)
        _, out = appdeploy.ssh_run(store, n.get("ip") or col.client(server).active_host, "ping", port=port, user=user,
                                   timeout=SSH_PROBE_TIMEOUT)
        ver = appdeploy.script_version(out)
    except Exception as e:  # noqa: BLE001  een controle mag nooit de pagina breken
        return paste("info", "Niet ingesteld of niet bereikbaar ({}). Alleen nodig voor de pagina Apps en Docker bijwerken.".format(str(e)[:120]))
    if ver >= appdeploy.SCRIPT_VERSION:
        return _row("deploy", "ok", title, "Versie {} (actueel)".format(ver))
    return paste("warn", "Verouderd (versie {}, nodig is {}). Plak het commando opnieuw op een node van dit cluster.".format(ver or "?", appdeploy.SCRIPT_VERSION))


def node_rows(col, store, server, node):
    ssh = ssh_row(col, store, server, node)
    rows = [ssh]
    if ssh["level"] == "ok" or (ssh.get("action") or {}).get("kind") == "command":     # anders is de node (nog) niet vertrouwd
        rows.append(deploy_row(current_app._get_current_object(), col, server, node))
    return rows + storage_rows(col, server, node)


def summary(rows):
    out = {"ok": 0, "warn": 0, "crit": 0, "info": 0}
    for r in rows:
        out[r["level"]] = out.get(r["level"], 0) + 1
    return out


# ------------------------------------------------------------------ API
def _admin():
    if g.get("scope") != "admin":
        abort(403)


def _store():
    return current_app.extensions["guestupdates"]


@bp.get("/api/setupcheck")
def api_setupcheck():
    _admin()
    col = current_app.extensions["collector"]
    names = [s["name"] for s in col.cfg.get("servers", [])]
    name = request.args.get("server") or (names[0] if names else None)
    if not name or name not in names:
        return jsonify({"servers": names, "server": None, "rows": [], "nodes": []})
    grp = col.group(name) or {}
    nodes = [{"name": n["name"], "ip": n.get("ip"), "status": n.get("status")} for n in grp.get("nodes", [])]
    return jsonify({"servers": names, "server": name, "rows": server_rows(col, name), "nodes": nodes,
                    "checked": int(time.time()), "demo": bool(col.cfg.get("demo"))})


@bp.post("/api/setupcheck/node")
def api_setupcheck_node():
    _admin()
    col = current_app.extensions["collector"]
    body = request.get_json(silent=True) or {}
    server, node = str(body.get("server") or ""), str(body.get("node") or "")
    grp = col.group(server)
    if not grp or not col.client(server) or not any(n["name"] == node for n in grp.get("nodes", [])):
        return jsonify({"error": "onbekende server of node"}), 404
    return jsonify({"server": server, "node": node, "rows": node_rows(col, _store(), server, node)})
