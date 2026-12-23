"""Docker-images bijwerken in containers en VM's (docker compose pull + up -d), één gast tegelijk.

Per gast: snapshot via de API (optioneel), daarna het script uit dockerscript.py:
  * container: via SSH naar de node met de app-sleutel (deploy.sh, opdracht 'dockerup'), dat het script met `pct exec` in de container draait;
  * VM:        via de QEMU guest agent van Proxmox (agent/exec), met het recht VM.GuestAgent.Unrestricted (Proxmox 9) of VM.Monitor.
Start een project niet goed op, dan draait het script de vorige images terug (de gegevens van de app niet).
Daarna kijkt PVE Fleet opnieuw welke updates er nog openstaan.
"""
import logging
import re
import secrets
import threading
import time

from flask import Blueprint, abort, current_app, g, jsonify, request

from . import appdeploy
from .dockerscript import DOCKERUP_SH
from .pve import PveError, PvePermissionError, q

log = logging.getLogger(__name__)
bp = Blueprint("dockerupdate", __name__)

_lock = threading.Lock()
JOB = {"job": None}
MIN_SCRIPT = 9            # 9: terugdraaien klopt, controle vooraf en duidelijke foutmeldingen
VM_TIMEOUT = 1800
POLL = 2.0
MARK = re.compile(r"^PVEFLEET-DOCKER (\S+) (ok|current|skip|fail|rollback|warn) ?(.*)$")


def _admin():
    if g.get("scope") != "admin":
        abort(403)


def _public(job, with_log=True):
    if not job:
        return None
    out = {k: job[k] for k in ("id", "status", "started", "finished", "who", "snapshot")}
    out["items"] = [dict(i) for i in job["items"]]
    if with_log:
        out["log"] = list(job["log"])
    return out


def _jl(job, msg):
    with _lock:
        job["log"].append("{}  {}".format(time.strftime("%H:%M:%S"), msg))
        if len(job["log"]) > 1500:
            job["log"] = job["log"][:20] + ["…"] + job["log"][-1400:]


def _clean(s):
    """Tekst uit een gast: geen stuurtekens en niet te lang (de gast bepaalt deze tekst)."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(s))[:300]


def find_guest(app, server, vmid):
    """(groep, rij) van een container of VM."""
    grp = app.extensions["collector"].group(server)
    if not grp:
        return None, None
    return grp, next((x for x in grp["guests"] if int(x["vmid"]) == int(vmid)), None)


def parse_result(text):
    """Uitslag per project uit de uitvoer van het script: ({project: (soort, tekst)}, fatale melding of None, 'PVEFLEET-OK' gezien)."""
    res, fatal, done = {}, None, False
    for line in (text or "").splitlines():
        line = line.strip()
        m = MARK.match(line)
        if m:
            res[m.group(1)[:60]] = (m.group(2), _clean(m.group(3)))
        elif line.startswith("PVEFLEET-FAIL "):
            fatal = _clean(line[14:])
        elif line == "PVEFLEET-OK":
            done = True
    return res, fatal, done


def summarize(res):
    """('ok'|'fail', korte tekst) uit de uitslag per project."""
    bad = [(p, v) for p, v in res.items() if v[0] in ("fail", "rollback")]
    if bad:
        return "fail", "; ".join("{}: {}".format(p, v[1] or v[0]) for p, v in bad)[:300]
    upd = [p for p, v in res.items() if v[0] in ("ok", "warn")]
    warn = [p for p, v in res.items() if v[0] == "warn"]
    skip = [p for p, v in res.items() if v[0] == "skip"]
    if not upd:
        msg = "niets nieuws" if any(v[0] == "current" for v in res.values()) else "niets bijgewerkt"
        return "ok", msg + ("; overgeslagen: " + ", ".join(skip) if skip else "")
    msg = "bijgewerkt: " + ", ".join(upd)
    if warn:
        msg += " (let op: " + ", ".join(warn) + " nog niet healthy)"
    if skip:
        msg += "; overgeslagen: " + ", ".join(skip)
    return "ok", msg[:300]


def _snapshot(c, node, kind, vmid):
    snap = appdeploy.SNAP_PREFIX + time.strftime("%y%m%d-%H%M%S")
    base = "/nodes/{}/{}/{}/snapshot".format(q(node), kind, int(vmid))
    try:
        taken = {x.get("name") for x in (c.get(base) or [])}
    except PveError:
        taken = set()
    b, i = snap, 2
    while snap in taken:
        snap, i = "{}-{}".format(b, i), i + 1
    appdeploy._wait_task(c, node, c.post(base, {"snapname": snap, "description": "PVE Fleet: voor Docker-updates"}))
    return snap


def _agent_run(c, node, vmid, script, on_start=None, timeout=VM_TIMEOUT, sleep=time.sleep):
    """Het script in een VM draaien via de guest agent. Geeft (exitcode, uitvoer)."""
    base = "/nodes/{}/qemu/{}".format(q(node), int(vmid))
    try:
        started = c.post(base + "/agent/exec", {"command": ["/bin/sh", "-c", script]}) or {}
    except PvePermissionError:
        raise PveError("het token mag de guest agent niet gebruiken. Geef het recht VM.GuestAgent.Unrestricted (Proxmox 9) of VM.Monitor "
                       "(Proxmox 8); zie Instellingen › Rechten, onderdeel «Updates in VM's».")
    except PveError as e:
        s = str(e).lower()
        if "not running" in s or "timeout" in s or "no qemu guest agent" in s:
            raise PveError("de guest agent van de VM reageert niet: staat hij aan (VM › Opties) en draait qemu-guest-agent in de VM?")
        raise
    pid = started.get("pid")
    if pid is None:
        raise PveError("de guest agent gaf geen proces terug")
    t0, st = time.time(), {}
    while True:
        st = c.get(base + "/agent/exec-status", {"pid": pid}) or {}
        if st.get("exited"):
            break
        if time.time() - t0 > timeout:
            raise PveError("het bijwerken duurde langer dan {} minuten; kijk zelf in de VM wat er nu draait".format(timeout // 60))
        sleep(POLL)
    return st.get("exitcode"), str(st.get("out-data") or "") + str(st.get("err-data") or "")


def run(app, job):
    store = app.extensions["appdeploy"]
    demo = bool(app.extensions["collector"].cfg.get("demo"))
    servers = set()
    checked = {}     # node-host -> foutmelding of None: kent deploy.sh 'dockerup'?
    for it in job["items"]:
        with _lock:
            it["state"] = "busy"
        _jl(job, "── {} ({}) ──".format(it.get("name") or "?", it["vmid"]))
        try:
            col = app.extensions["collector"]
            c = col.client(it["server"])
            grp, row = find_guest(app, it["server"], it["vmid"])
            if not c or not row:
                raise PveError("de VM of container is niet gevonden")
            if row["status"] != "running":
                with _lock:
                    it.update(state="skip", msg="draait niet")
                _jl(job, "Overgeslagen: draait niet.")
                continue
            kind = "qemu" if row["type"] == "qemu" else "lxc"
            node = row["node"]
            servers.add(it["server"])
            port = user = host = None
            if kind == "lxc" and not demo:
                port, user = appdeploy._ssh_opts(app, it["server"])
                host = appdeploy._node_host(app, grp, it["server"], node)
                if host not in checked:
                    try:
                        _, pong = appdeploy.ssh_run(store, host, "ping", port=port, user=user, timeout=30)
                        v = appdeploy.script_version(pong)
                        checked[host] = None if v >= MIN_SCRIPT else (
                            "het script op node {} is te oud (versie {}). Plak het commando 'APPS & DOCKER' van de pagina Apps (Instellen) "
                            "opnieuw op een node; dat is een ander commando dan dat van de controle op updates.".format(node, v or "?"))
                    except PveError as e:
                        checked[host] = str(e)
                if checked[host]:
                    raise PveError(checked[host])
            if job["snapshot"]:
                try:
                    snap = _snapshot(c, node, kind, it["vmid"])
                except PveError as e:
                    raise PveError("een snapshot maken lukt niet ({}). Dat komt vaak door de opslag (gewoon LVM of een map kan geen snapshots). "
                                   "Maak een back-up, of start het bijwerken opnieuw met de snapshot uit.".format(e))
                with _lock:
                    it["snapname"] = snap
                _jl(job, "Snapshot gemaakt: {}".format(snap))
            if demo:
                text = _demo_run(it, job)
            elif kind == "lxc":
                lines = []

                def on_line(s, lines=lines):
                    t = s.strip()
                    if t and t != "PVEFLEET-OK" and not t.startswith("PVEFLEET-DOCKER "):
                        lines.append(t)
                        _jl(job, "│ " + _clean(t.replace("PVEFLEET-FAIL ", "")))
                rc, text = appdeploy.ssh_run(store, host, "dockerup {}".format(int(it["vmid"])), on_line=on_line, port=port, user=user, timeout=3600)
                if "onbekende opdracht" in text:
                    raise PveError("het script op de node is te oud. Plak het commando 'APPS & DOCKER' van de pagina Apps (Instellen) opnieuw op een node.")
            else:
                _jl(job, "Docker bijwerken in de VM via de guest agent (de uitvoer komt pas als het klaar is)…")
                _, text = _agent_run(c, node, it["vmid"], DOCKERUP_SH)
                for line in text.splitlines():
                    if line.strip() and line.strip() != "PVEFLEET-OK" and not line.startswith("PVEFLEET-DOCKER "):
                        _jl(job, "│ " + _clean(line.strip().replace("PVEFLEET-FAIL ", "")))
            res, fatal, done = parse_result(text)
            if fatal:
                raise PveError(fatal)
            if not res and not done:
                raise PveError("het script gaf geen uitslag")
            state, msg = summarize(res)
            for p, (soort, tekst) in res.items():
                _jl(job, "{} → {}{}".format(p, soort, ": " + tekst if tekst else ""))
            with _lock:
                it.update(state=state, msg=msg, rolled_back=any(v[0] == "rollback" for v in res.values()))
            _jl(job, ("Klaar: " if state == "ok" else "Mislukt: ") + msg)
            if state == "fail" and it.get("snapname"):
                _jl(job, "De snapshot {} staat klaar als je ook de gegevens terug wilt (pagina van de VM of container).".format(it["snapname"]))
            if job["snapshot"] and state == "ok":
                appdeploy._cleanup_snapshots(c, node, it["vmid"], lambda m: _jl(job, m), kind=kind)
        except PveError as e:
            with _lock:
                it.update(state="fail", msg=_clean(e))
            _jl(job, "Mislukt: {}".format(e))
            if it.get("snapname"):
                _jl(job, "De snapshot {} staat klaar als je terug wilt (pagina van de VM of container).".format(it["snapname"]))
        except OSError as e:
            with _lock:
                it.update(state="fail", msg=_clean(e))
            _jl(job, "Mislukt: {}".format(e))
        except Exception as e:  # noqa: BLE001
            log.exception("docker-update")
            with _lock:
                it.update(state="fail", msg=_clean(e))
            _jl(job, "Onverwachte fout: {}".format(e))
    ok = sum(1 for i in job["items"] if i["state"] == "ok")
    bad = sum(1 for i in job["items"] if i["state"] == "fail")
    with _lock:
        job.update(status="done", finished=time.time())
    _jl(job, "Klaar: {} gelukt{}.".format(ok, ", {} mislukt".format(bad) if bad else ""))
    try:
        from .actions import audit
        audit({"who": job.get("who"), "action": "docker_update", "ok": bad == 0,
               "label": "Docker bijgewerkt: {} gelukt, {} mislukt".format(ok, bad)})
    except Exception:  # noqa: BLE001
        pass
    from . import guestupdates
    for server in servers:
        guestupdates._run_bg(app, server)


def _demo_run(it, job):
    from . import demo as demo_mod
    for line in ("[demo] nieuwe images ophalen", "[demo] containers met een nieuwe image opnieuw starten"):
        time.sleep(0.5)
        _jl(job, "│ " + line)
    demo_mod.STATE.setdefault("docker_updated", set()).add(int(it["vmid"]))
    return "PVEFLEET-DOCKER demo ok bijgewerkt en gestart\nPVEFLEET-OK\n"


def init_app(app):
    app.register_blueprint(bp)


@bp.get("/api/guest-updates/docker-update")
def api_status():
    _admin()
    return jsonify({"job": _public(JOB["job"]), "enabled": appdeploy._enabled(current_app.extensions["appdeploy"])})


@bp.post("/api/guest-updates/docker-update")
def api_start():
    _admin()
    app = current_app._get_current_object()
    if not appdeploy._enabled(app.extensions["appdeploy"]):
        return jsonify({"error": "Hiervoor is de app-sleutel nodig. Stel die eerst in op de pagina Apps (Instellen); "
                                 "had je dat al gedaan, plak het installatiecommando daar dan opnieuw."}), 409
    with _lock:
        cur = JOB["job"]
        if cur and cur["status"] == "running":
            return jsonify({"error": "Er wordt al Docker bijgewerkt", "job": cur["id"]}), 409
    body = request.get_json(silent=True) or {}
    items = []
    for t in body.get("targets") or []:
        try:
            server, vmid = str(t["server"]), int(t["vmid"])
        except (KeyError, TypeError, ValueError):
            continue
        if any(i["server"] == server and i["vmid"] == vmid for i in items):
            continue
        _, row = find_guest(app, server, vmid)
        if row:
            items.append({"server": server, "vmid": vmid, "name": row["name"], "type": row["type"], "state": "wait", "msg": None})
    if not items:
        return jsonify({"error": "Kies minstens één VM of container"}), 400
    job = {"id": secrets.token_hex(6), "status": "running", "started": time.time(), "finished": None, "who": g.who,
           "snapshot": body.get("snapshot", True) is not False, "items": items, "log": []}
    with _lock:
        JOB["job"] = job
    _jl(job, "Gestart door {}: {} VM('s) of container(s){}".format(g.who, len(items), ", met snapshot vooraf" if job["snapshot"] else ""))
    threading.Thread(target=run, args=(app, job), daemon=True, name="docker-update").start()
    return jsonify({"ok": True, "job": _public(job, False)})
