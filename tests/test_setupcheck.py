"""1.5.7: the setup check lists what is ready and what is missing, per server and per node."""
import os, sys, tempfile, logging
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root); logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1
os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app.pve import PveError
from app import create_app, setupcheck, sshtrust

app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["settings"]
store.set_admin("admin", "pw-1234567"); col.poll_all()
cl = app.test_client(); H = {"X-PVEF": "1"}

# not logged in: nothing
t("anonymous: API refused", cl.get("/api/setupcheck").status_code in (401, 403))
t("anonymous: page refused or redirected", cl.get("/setup-check").status_code in (302, 401, 403))
with cl.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()

t("page loads", cl.get("/setup-check").status_code == 200)
j = cl.get("/api/setupcheck").get_json()
t("lists servers and nodes", j["server"] == "cluster-home" and [n["name"] for n in j["nodes"]] == ["pve-01", "pve-02", "pve-03"])
ids = [r["id"] for r in j["rows"]]
t("server rows: connect, view, actions, console, optional", ids == ["connect", "view", "actions", "console", "optional"])
t("demo token has all permissions: all ok", all(r["level"] == "ok" for r in j["rows"]))
t("unknown server falls back to an empty list", cl.get("/api/setupcheck?server=nope").get_json()["server"] is None)

def node(name, server="cluster-home"):
    r = cl.post("/api/setupcheck/node", json={"server": server, "node": name}, headers=H)
    return r, r.get_json()
r, d = node("pve-01")
t("node rows: ssh, deploy, snap, backup", r.status_code == 200 and [x["id"] for x in d["rows"]] == ["ssh", "deploy", "snap", "backup"])
r, d = node("pve-02")
ssh = d["rows"][0]
t("missing key: warn, with a command to paste", ssh["level"] == "warn" and ssh["action"]["kind"] == "command" and "authorized_keys" in ssh["action"]["text"])
t("the command holds a public key, never the private key", "PRIVATE" not in ssh["action"]["text"] and "ssh-ed25519" in ssh["action"]["text"])
t("unknown node: 404", node("nope")[0].status_code == 404)
t("unknown server: 404", node("pve-01", "nope")[0].status_code == 404)
t("the node check needs the X-PVEF header", cl.post("/api/setupcheck/node", json={"server": "cluster-home", "node": "pve-01"}).status_code in (400, 403))
with cl.session_transaction() as s:
    pass

# ssh states (the real probe is replaced: no network here)
def with_probe(res):
    orig = setupcheck.probe_ssh
    setupcheck.probe_ssh = lambda *a, **k: res
    col.cfg["demo"] = False
    try:
        return setupcheck.ssh_row(col, app.extensions["guestupdates"], "cluster-home", "pve-01")
    finally:
        setupcheck.probe_ssh = orig; col.cfg["demo"] = True
r = with_probe({"state": "ok"}); t("ssh ok", r["level"] == "ok" and "action" not in r)
r = with_probe({"state": "hostkey_unknown", "host": "192.168.1.11", "fp": "SHA256:abc"})
t("unknown host key: warn, trust action holds host and fingerprint", r["level"] == "warn" and r["action"] == {"kind": "trust", "host": "192.168.1.11", "fp": "SHA256:abc", "verify": "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"})
r = with_probe({"state": "hostkey_changed"})
t("changed host key: critical, never offers to trust", r["level"] == "crit" and r["action"]["kind"] == "info")
r = with_probe({"state": "key_missing"}); t("key refused: command", r["level"] == "warn" and r["action"]["kind"] == "command")
r = with_probe({"state": "unreachable", "error": "timed out"}); t("unreachable: warn with the reason", r["level"] == "warn" and "timed out" in r["detail"])

# the APPS & DOCKER script version (the real SSH call is replaced)
from app import appdeploy
def deploy(out):
    orig = appdeploy.ssh_run
    def fake(*a, **k):
        if isinstance(out, Exception): raise out
        return 0, out
    appdeploy.ssh_run = fake; col.cfg["demo"] = False
    try:
        with app.app_context():
            return setupcheck.deploy_row(app, col, "cluster-home", "pve-01")
    finally:
        appdeploy.ssh_run = orig; col.cfg["demo"] = True
r = deploy("PVEFLEET-DEPLOY {} pve-01".format(appdeploy.SCRIPT_VERSION)); t("deploy script current: ok", r["level"] == "ok" and "action" not in r)
r = deploy("PVEFLEET-DEPLOY 6 pve-01"); t("deploy script old: warn with the APPS & DOCKER command", r["level"] == "warn" and "6" in r["detail"] and "APPS & DOCKER" in r["action"]["text"])
r = deploy(PveError("weigert")); t("deploy script not set up: info, not a warning", r["level"] == "info")

# an unexpected error in the probe never breaks the page
orig = setupcheck.probe_ssh
def boom(*a, **k): raise RuntimeError("boom")
setupcheck.probe_ssh = boom; col.cfg["demo"] = False
r = setupcheck.ssh_row(col, app.extensions["guestupdates"], "cluster-home", "pve-01")
setupcheck.probe_ssh = orig; col.cfg["demo"] = True
t("probe crash: a warning row, not a 500", r["level"] == "warn")

# a real probe: an unknown host key is only remembered as pending, not trusted
import threading, socket, paramiko
class Srv(paramiko.ServerInterface):
    def check_auth_publickey(self, u, k): return paramiko.AUTH_FAILED
    def get_allowed_auths(self, u): return "publickey"
hk = paramiko.RSAKey.generate(2048)
ls = socket.socket(); ls.bind(("127.0.0.1", 0)); ls.listen(5); port = ls.getsockname()[1]
def serve():
    for _ in range(2):
        try:
            c, _a = ls.accept(); tr = paramiko.Transport(c); tr.add_server_key(hk); tr.start_server(server=Srv()); tr.join(3)
        except Exception: pass
threading.Thread(target=serve, daemon=True).start()
gu = app.extensions["guestupdates"]
res = setupcheck.probe_ssh(gu, "127.0.0.1", port, "root")
t("real probe: unknown host key reported with fingerprint", res["state"] == "hostkey_unknown" and str(res.get("fp", "")).startswith("SHA256:"))
t("real probe: the key is pending, not written to known_hosts", any(p["host"] in ("127.0.0.1", "[127.0.0.1]:%d" % port) for p in sshtrust.pending())
  and "127.0.0.1" not in open(os.path.join(gu.ssh_dir, "known_hosts")).read())
sshtrust.trust(os.path.join(gu.ssh_dir, "known_hosts"), res["host"], res["fp"])
res = setupcheck.probe_ssh(gu, "127.0.0.1", port, "root")
t("after trusting: the next state is 'key refused'", res["state"] == "key_missing")
ls.close()

# storage rows
def rows_for(storage, node="n1"):
    class G:  # tiny stand-in for the collector
        cfg = {}
        def group(self, s): return {"storage": storage}
    return {r["id"]: r for r in setupcheck.storage_rows(G(), "x", node)}
S = lambda name, typ, content, shared=False, node="n1", status="available": {"node": node, "name": name, "type": typ, "content": content, "shared": shared, "status": status}
r = rows_for([S("VMStorage", "lvm", "images,rootdir"), S("local", "dir", "backup,iso,vztmpl")])
t("lvm (thick) only: snapshots critical; backup only local: warn", r["snap"]["level"] == "crit" and r["backup"]["level"] == "warn")
t("the snapshot row says it is an estimate", "inschatting" in r["snap"]["action"]["text"])
r = rows_for([S("local-lvm", "lvmthin", "images,rootdir"), S("nfs1", "nfs", "backup", True)])
t("lvm-thin + nfs: both ok", r["snap"]["level"] == "ok" and r["backup"]["level"] == "ok")
r = rows_for([S("zfs", "zfspool", "images,rootdir"), S("VMStorage", "lvm", "images,rootdir"), S("pbs", "pbs", "backup")])
t("mixed: warn", r["snap"]["level"] == "warn")
r = rows_for([S("local", "dir", "iso")])
t("no backup storage: critical", r["backup"]["level"] == "crit" and r["snap"]["level"] == "info")
r = rows_for([S("a", "dir", "backup", True)])
t("shared dir storage counts as outside the server", r["backup"]["level"] == "ok")
r = rows_for([S("z", "zfspool", "rootdir", node="other")])
t("storage of another node is ignored", r["snap"]["level"] == "info")
r = rows_for([S("z", "zfspool", "rootdir", status="unknown")])
t("unreachable storage is ignored", r["snap"]["level"] == "info")

# permissions: missing ones give the pveum commands
from app import servers_api
orig = servers_api.check_permissions
servers_api.check_permissions = lambda c, tid, v=None: {"perms": [
    {"key": "view", "ok": True, "missing": []}, {"key": "power", "ok": False, "missing": ["VM.PowerMgmt"]},
    {"key": "console", "ok": False, "missing": ["VM.Console"]}, {"key": "shell", "ok": True, "missing": []},
    {"key": "jobs", "ok": False, "optional": True, "label": "Back-upjobs (optioneel)", "missing": ["Sys.Modify"]}],
    "commands": "pveum acl modify / --users dashboard@pve --roles PVEAuditor,FleetOperator", "optional_commands": "pveum role add FleetJobs"}
rows = {r["id"]: r for r in setupcheck.server_rows(col, "cluster-home")}
servers_api.check_permissions = orig
t("missing action rights: warn, names the right and gives the command", rows["actions"]["level"] == "warn" and "VM.PowerMgmt" in rows["actions"]["detail"] and "pveum acl modify" in rows["actions"]["action"]["text"])
t("missing console right: warn", rows["console"]["level"] == "warn" and "VM.Console" in rows["console"]["detail"])
t("optional rights: info, not a warning", rows["optional"]["level"] == "info")
t("view right present: ok", rows["view"]["level"] == "ok")
servers_api.check_permissions = lambda c, tid, v=None: {"perms": None, "perms_error": "boom"}
rows = setupcheck.server_rows(col, "cluster-home"); servers_api.check_permissions = orig
t("rights unreadable: a warning, no crash", rows[-1]["level"] == "warn")

# kiosk screens must not reach it
with cl.session_transaction() as s:
    s.clear()
t("logged out again: refused", cl.get("/api/setupcheck").status_code in (401, 403))
print("klaar,", bad, "fouten"); sys.exit(1 if bad else 0)
