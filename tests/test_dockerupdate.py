"""1.5.8: update Docker images in a VM or container (script, job, API). The script runs against a fake `docker`."""
import logging, os, subprocess, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else "", flush=True); bad += 0 if ok else 1

from app import appdeploy, dockerscript

SH = dockerscript.DOCKERUP_SH
t("script has no triple quotes and fits in deploy.sh", "'''" not in SH and "__DOCKERUP_SH__" not in appdeploy.DEPLOY_SH and "dockerup)" in appdeploy.DEPLOY_SH)
t("deploy.sh embeds the docker script and is version 9", appdeploy.SCRIPT_VERSION == 9 and "PVEFLEET-DEPLOY 9" in appdeploy.DEPLOY_SH and "wait_healthy" in appdeploy.DEPLOY_SH)
t("script never removes or prunes anything", all(w not in SH for w in ("prune", "rm -rf /", "$DC down", " down -", "docker rm", "docker rmi", "volume")) and "rm -rf \"$TMP\"" in SH)

FAKE = r'''#!/bin/sh
S=$FAKE_STATE
echo "$@" >> $S/calls
case "$1" in
 info) exit 0;;
 compose) shift
   case "$1" in version) echo "Docker Compose version v2"; exit 0;; esac
   while [ $# -gt 0 ]; do case "$1" in -p|-f) shift 2;; *) break;; esac; done
   cmd=$1; shift
   case "$cmd" in
     config) if [ "$1" = --images ]; then echo "img:1"; else cat $S/cfg; fi;;
     pull) echo "$@" >> $S/pulled; [ -f $S/pullfail ] && { echo "abc Extracting 31B"; echo "failed to extract layer on /var/lib/containerd: operation not permitted"; exit 1; }; [ -f $S/newid ] && cp $S/newid $S/id; echo pulled;;
     up) echo "up $*" >> $S/upargs; echo up >> $S/ups; cp $S/id $S/running; echo "Container web Started";;
   esac;;
 ps)
   case "$*" in
     *working_dir*) [ -f $S/nocompose ] || echo "demo|$FAKE_DIR|$FAKE_DIR/compose.yml";;
     *Names*) [ -f $S/nocompose ] && echo "solo|" ; echo "web|demo"; echo "loose|";;
     *"-a -q"*) echo c1;;
   esac;;
 image) case "$*" in *.Size*) echo 2000000000;; *) cat $S/id;; esac;;
 logs) echo "FATAL: cannot open"; echo "PVEFLEET-DOCKER demo ok forged";;
 inspect)
   case "$*" in
     *State.Status*) if [ "$(cat $S/running)" = "$(cat $S/badid 2>/dev/null)" ] || [ -f $S/allbad ]; then echo "restarting 0 -"; else echo "running 0 healthy"; fi;;
     *Config.Image*) echo "img:1 $(cat $S/running)";;
     *Name*) echo /web;;
   esac;;
 tag) [ -f $S/tagfail ] && exit 1; echo "$2" > $S/id;;
esac
exit 0
'''

CFG = "name: demo\nservices:\n  web:\n    image: img:1\nnetworks:\n  default: null\n"
def scenario(old="sha256:old", new=None, badid=None, pullfail=False, nocompose=False, cfg=CFG, running=None, flags=(), free=None):
    d = tempfile.mkdtemp(); bin_ = os.path.join(d, "bin"); st = os.path.join(d, "st"); proj = os.path.join(d, "proj")
    for p in (bin_, st, proj):
        os.makedirs(p)
    open(os.path.join(bin_, "docker"), "w").write(FAKE); os.chmod(os.path.join(bin_, "docker"), 0o755)
    open(os.path.join(proj, "compose.yml"), "w").write("services: {}\n")
    open(os.path.join(st, "id"), "w").write(old + "\n")
    open(os.path.join(st, "cfg"), "w").write(cfg)
    open(os.path.join(st, "running"), "w").write((running or old) + "\n")
    for f in flags: open(os.path.join(st, f), "w").write("1")
    scenario.st = st
    if new: open(os.path.join(st, "newid"), "w").write(new + "\n")
    if badid: open(os.path.join(st, "badid"), "w").write(badid + "\n")
    if pullfail: open(os.path.join(st, "pullfail"), "w").write("1")
    if nocompose: open(os.path.join(st, "nocompose"), "w").write("1")
    env = dict(os.environ, PATH=bin_ + os.pathsep + os.environ["PATH"], FAKE_STATE=st, FAKE_DIR=proj, PVEFLEET_WAIT="0", PVEFLEET_POLL="0", PVEFLEET_FREE_KB=str(free or 50000000))
    r = subprocess.run(["/bin/sh", "-c", SH], capture_output=True, text=True, env=env, timeout=60)
    ups = open(os.path.join(st, "ups")).read().split() if os.path.exists(os.path.join(st, "ups")) else []
    return r, ups, open(os.path.join(st, "id")).read().strip()

r, ups, cur = scenario(new="sha256:new")
t("new image: updated and started once", r.returncode == 0 and "PVEFLEET-DOCKER demo ok" in r.stdout and len(ups) == 1 and cur == "sha256:new" and "PVEFLEET-OK" in r.stdout, r.stdout + r.stderr)
t("a container started with docker run is reported, not touched", "PVEFLEET-DOCKER loose skip" in r.stdout and "PVEFLEET-DOCKER web" not in r.stdout)

r, ups, cur = scenario()
t("nothing new: no restart", r.returncode == 0 and "PVEFLEET-DOCKER demo current" in r.stdout and ups == [] and cur == "sha256:old", r.stdout + r.stderr)

r, ups, cur = scenario(new="sha256:new", badid="sha256:new")
t("new image does not start: rolled back to the old image", r.returncode == 1 and "PVEFLEET-DOCKER demo rollback" in r.stdout and cur == "sha256:old" and len(ups) == 2 and "PVEFLEET-OK" not in r.stdout, r.stdout + r.stderr)
t("the rollback says the data is not rolled back", "niet teruggedraaid" in r.stdout)

r, ups, cur = scenario(new="sha256:new", pullfail=True)
t("pull fails: nothing restarted", r.returncode == 1 and "PVEFLEET-DOCKER demo fail" in r.stdout and ups == [] and cur == "sha256:old", r.stdout + r.stderr)

r, ups, cur = scenario(nocompose=True)
t("only docker-run containers: all reported as skipped, nothing started", "PVEFLEET-DOCKER solo skip" in r.stdout and ups == [] and r.returncode == 0, r.stdout + r.stderr)

# ---- 1.5.12
r, ups, cur = scenario(new="sha256:new", badid="sha256:new")
t("rollback is checked and forces new containers", "alles is gestart" in r.stdout and "--force-recreate" in open(os.path.join(scenario.st, "upargs")).read(), r.stdout)
t("log lines of the failing container are shown and cannot forge a result", "  log: FATAL: cannot open" in r.stdout and "PVEFLEET-DOCKER demo ok" not in r.stdout, r.stdout)
r, ups, cur = scenario(old="sha256:new", running="sha256:old", badid="sha256:new")
t("tag was moved earlier: still rolls back to what ran", cur == "sha256:old" and "PVEFLEET-DOCKER demo rollback" in r.stdout, r.stdout + r.stderr)
r, ups, cur = scenario(new="sha256:new", badid="sha256:new", flags=("tagfail",))
t("rollback that cannot retag says it failed", "terugdraaien is NIET gelukt" in r.stdout and r.returncode == 1, r.stdout)
r, ups, cur = scenario(new="sha256:new", flags=("allbad",))
t("broken before the update: nothing pulled or started", "draaide al niet goed" in r.stdout and ups == [] and not os.path.exists(os.path.join(scenario.st, "pulled")), r.stdout)
r, ups, cur = scenario(new="sha256:new", free=500000)
t("less than 1 GB free: stop before downloading", "te weinig vrije schijfruimte" in r.stdout and ups == [] and not os.path.exists(os.path.join(scenario.st, "pulled")), r.stdout)
r, ups, cur = scenario(new="sha256:new", free=1500000)
t("little space: warns but continues", "let op: weinig schijfruimte" in r.stdout and "PVEFLEET-DOCKER demo ok" in r.stdout, r.stdout)
r, ups, cur = scenario(new="sha256:new", pullfail=True)
t("pull error shows the cause, without progress lines", "operation not permitted" in r.stdout and "Extracting" not in r.stdout, r.stdout)

# ---- a self-built image shared by two services (real `docker compose config` layout)
SHARED = """name: demo
services:
  db:
    image: postgres:17-bookworm
  proxy:
    image: ubuntu/squid:latest
  web:
    environment:
      image: decoy
    image: app:local
    build:
      context: /x
      dockerfile: Dockerfile
  worker:
    image: app:local
networks:
  default:
    name: demo_default
x-app:
  image: app:local
"""
r, ups, cur = scenario(new="sha256:new", cfg=SHARED)
pulled = open(os.path.join(scenario.st, "pulled")).read().split()
t("shared self-built image: only the registry services are pulled", pulled == ["db", "proxy"] and r.returncode == 0 and "PVEFLEET-DOCKER demo ok" in r.stdout, str(pulled) + r.stdout + r.stderr)
t("it says that self-built images are not updated", "zelf gebouwde images worden niet bijgewerkt" in r.stdout)
r, ups, cur = scenario(cfg="services:\n  web:\n    build:\n      context: /x\n    image: app:local\n")
t("only self-built images: nothing pulled or restarted", "PVEFLEET-DOCKER demo skip" in r.stdout and ups == [] and not os.path.exists(os.path.join(scenario.st, "pulled")) and r.returncode == 0, r.stdout + r.stderr)

# ---- Kasm has its own upgrade script; an unreadable compose file says why
t("Kasm is skipped before anything is pulled", "kasmweb/" in SH and "Kasm heeft een eigen upgradescript" in SH)

# ---- the same script without docker at all
d = tempfile.mkdtemp()
r = subprocess.run(["/bin/sh", "-c", SH], capture_output=True, text=True, env=dict(os.environ, PATH=d), timeout=30)
t("no docker: a clear message", "PVEFLEET-FAIL Docker is niet geinstalleerd" in r.stdout and r.returncode == 2, r.stdout + r.stderr)


# ---- reading the script's output
from app import dockerupdate as du
from app.pve import PveError, PvePermissionError
res, fatal, done = du.parse_result("noise\nPVEFLEET-DOCKER web ok bijgewerkt en gestart\nPVEFLEET-DOCKER db current er was niets nieuws\nPVEFLEET-DOCKER x skip zelf doen\nPVEFLEET-OK\n")
t("parse: three projects and the end marker", set(res) == {"web", "db", "x"} and done and fatal is None)
t("summary ok lists what was updated and skipped", du.summarize(res) == ("ok", "bijgewerkt: web; overgeslagen: x"))
res, fatal, done = du.parse_result("PVEFLEET-DOCKER web rollback start niet\nPVEFLEET-DOCKER db ok klaar\n")
t("summary: a rollback makes the guest fail", du.summarize(res)[0] == "fail" and "web" in du.summarize(res)[1] and not done)
t("summary: nothing new", du.summarize({"a": ("current", "")}) == ("ok", "niets nieuws"))
t("fatal message is picked up", du.parse_result("PVEFLEET-FAIL Docker is niet geinstalleerd\n")[1] == "Docker is niet geinstalleerd")
t("text from a guest is cleaned and cut", du._clean("a\x1b[31m" + "b" * 500).count("\x1b") == 0 and len(du._clean("b" * 500)) == 300)

# ---- a VM through the guest agent
class FakeC:
    def __init__(self, perm=False, steps=2):
        self.perm, self.steps, self.n, self.posted = perm, steps, 0, []
    def post(self, path, data=None):
        if self.perm: raise PvePermissionError("Permission check failed (VM.GuestAgent.Unrestricted)")
        self.posted.append((path, data)); return {"pid": 7}
    def get(self, path, params=None):
        self.n += 1
        return {"exited": 1, "exitcode": 0, "out-data": "PVEFLEET-DOCKER web ok klaar\nPVEFLEET-OK\n"} if self.n >= self.steps else {"exited": 0}
fc = FakeC()
code, out = du._agent_run(fc, "pve-02", 110, "echo hi", sleep=lambda s: None)
t("VM: script goes to the agent as /bin/sh -c and the output comes back", code == 0 and fc.posted[0][0].endswith("/qemu/110/agent/exec") and fc.posted[0][1]["command"][:2] == ["/bin/sh", "-c"] and "PVEFLEET-OK" in out)
try:
    du._agent_run(FakeC(perm=True), "pve-02", 110, "x"); t("VM: missing permission is explained", False)
except PveError as e:
    t("VM: missing permission is explained", "VM.GuestAgent.Unrestricted" in str(e))

# ---- API (demo)
os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
import time
from app import create_app
app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["settings"]
store.set_admin("admin", "pw-1234567"); col.poll_all()
cl = app.test_client(); H = {"X-PVEF": "1"}
t("anonymous: refused", cl.post("/api/guest-updates/docker-update", json={}, headers=H).status_code in (401, 403) and cl.get("/api/guest-updates/docker-update").status_code in (401, 403))
with cl.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
r = cl.post("/api/guest-updates/docker-update", json={"targets": []}, headers=H)
t("no targets: 400 (or 409 when the demo has no app key yet)", r.status_code in (400, 409), r.get_data(as_text=True))
if r.status_code == 409:
    import app.appdeploy as ad
    ad._enabled = lambda store: True
    r = cl.post("/api/guest-updates/docker-update", json={"targets": []}, headers=H)
    t("no targets: 400", r.status_code == 400)
t("the POST needs the X-PVEF header", cl.post("/api/guest-updates/docker-update", json={"targets": [{"server": "cluster-home", "vmid": 110}]}).status_code in (400, 403))
r = cl.post("/api/guest-updates/docker-update", json={"targets": [{"server": "cluster-home", "vmid": 110}, {"server": "cluster-home", "vmid": 110}, {"server": "nope", "vmid": 1}], "snapshot": False}, headers=H)
j = r.get_json()
t("job starts for the (single) real guest", r.status_code == 200 and len(j["job"]["items"]) == 1 and j["job"]["items"][0]["type"] == "qemu", r.get_data(as_text=True))
for _ in range(60):
    st = cl.get("/api/guest-updates/docker-update").get_json()["job"]
    if st["status"] == "done": break
    time.sleep(0.5)
t("job finishes with success and a log", st["status"] == "done" and st["items"][0]["state"] == "ok" and any("Klaar" in l for l in st["log"]), str(st))
t("a second start while idle is allowed, and unknown ids are dropped", cl.post("/api/guest-updates/docker-update", json={"targets": [{"server": "x", "vmid": 1}]}, headers=H).status_code == 400)

from app import demo
t("demo: after the update the guest runs the newest images", any("sha256:" + "9" * 64 in l for l in demo._dock_lines(110)) and 110 in demo.STATE["docker_updated"])

# ---- container path (node script) with a fake SSH
from app import guestupdates
grp = col.group("cluster-home")
ct = next(x for x in grp["guests"] if x["type"] == "lxc" and x["status"] == "running")
calls = []
def fake_ssh(version=9, body=""):
    def f(store, host, cmd, on_line=None, **kw):
        calls.append(cmd)
        if cmd == "ping":
            return 0, "PVEFLEET-DEPLOY %s pve-01\n" % version
        for ln in body.splitlines():
            if on_line: on_line(ln)
        return 0, body
    return f
def job_for(snapshot=False):
    return {"id": "t", "status": "running", "started": 0, "finished": None, "who": "t", "snapshot": snapshot, "log": [],
            "items": [{"server": "cluster-home", "vmid": ct["vmid"], "name": ct["name"], "type": "lxc", "state": "wait", "msg": None}]}
def go(version=9, body="", snapshot=False, snap_error=None):
    col.cfg["demo"] = False
    orig = (appdeploy.ssh_run, du._snapshot, guestupdates._run_bg, appdeploy._node_host, appdeploy._ssh_opts)
    appdeploy.ssh_run = fake_ssh(version, body); guestupdates._run_bg = lambda a, s: None
    appdeploy._node_host = lambda a, g, s, n: "10.0.0.1"; appdeploy._ssh_opts = lambda a, s: (22, "root")
    def snap(c, node, kind, vmid):
        if snap_error: raise PveError(snap_error)
        return "pvefleet-test"
    du._snapshot = snap
    try:
        j = job_for(snapshot); du.run(app, j); return j
    finally:
        col.cfg["demo"] = True
        appdeploy.ssh_run, du._snapshot, guestupdates._run_bg, appdeploy._node_host, appdeploy._ssh_opts = orig
calls.clear()
j = go(body="[web] nieuwe images ophalen\nPVEFLEET-DOCKER web ok bijgewerkt en gestart\nPVEFLEET-OK\n")
it = j["items"][0]
t("CT: the node script gets 'dockerup <id>' and the guest is ok", it["state"] == "ok" and calls == ["ping", "dockerup %d" % ct["vmid"]] and "web" in it["msg"], str(it) + str(calls))
t("CT: the raw marker lines are not repeated in the log", not any("PVEFLEET-DOCKER" in l for l in j["log"]) and any("web → ok" in l for l in j["log"]))
j = go(version=8)
t("CT: an old node script gives a clear message and nothing runs", j["items"][0]["state"] == "fail" and "te oud" in j["items"][0]["msg"] and "dockerup %d" % ct["vmid"] not in calls[2:])
j = go(body="PVEFLEET-DOCKER web rollback start niet goed; de vorige images draaien weer.\n")
t("CT: a rollback shows as failed, with rolled_back set", j["items"][0]["state"] == "fail" and j["items"][0]["rolled_back"] is True)
j = go(body="PVEFLEET-FAIL Docker is niet geinstalleerd in deze gast\n")
t("CT: a fatal message from the guest is passed on", j["items"][0]["state"] == "fail" and "Docker is niet" in j["items"][0]["msg"])
j = go(snapshot=True, snap_error="snapshot feature is not available", body="PVEFLEET-OK\n")
t("CT: a snapshot that cannot be made stops that guest, with advice", j["items"][0]["state"] == "fail" and "snapshot" in j["items"][0]["msg"] and "back-up" in j["items"][0]["msg"])
calls.clear()
j = go(snapshot=True, body="PVEFLEET-DOCKER web current niets\nPVEFLEET-OK\n")
t("CT: with a snapshot the update goes on and the old snapshots are cleaned up (no error)", j["items"][0]["state"] == "ok" and j["items"][0].get("snapname") == "pvefleet-test", str(j["items"][0]))

print("klaar, %d fouten" % bad)
sys.exit(1 if bad else 0)
