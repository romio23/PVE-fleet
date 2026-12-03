"""Updates in VMs (1.2.0): read-only check via the QEMU guest agent, plus the SSH button's inputs."""
import os, sys, tempfile, time, logging
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, guestupdates, vmupdates, servers_api
from app.pve import PveError, PvePermissionError

# ---- 1. the script that runs in the VM
inner = vmupdates.inner_script(guestupdates.CHECK_SH)
t("inner script is the per-guest part", "apt-get -s" in inner and "EOS" not in inner and "pct" not in inner and inner.startswith("export LC_ALL=C"))
t("script never installs anything", not any(w in inner for w in ("apt-get -y", "upgrade -y", "dist-upgrade -y", " install ", "apk upgrade", "dnf -y")))
for v, want in (("1", True), ("0", False), ("", False), ("enabled=1,fstrim_cloned_disks=1", True), ("enabled=0", False), (None, False)):
    t("agent option %r -> %s" % (v, want), vmupdates.agent_enabled({"agent": v} if v is not None else {}) == want)

# ---- 2. one VM, with a fake Proxmox client
class C:
    def __init__(self, cfg=None, osinfo=None, out="pm=apt n=3 sec=1\nos=Debian GNU/Linux 12 (bookworm)\n", polls=2, exc=None, execexc=None):
        self.cfg, self.osinfo, self.out, self.polls, self.exc, self.execexc, self.calls = cfg if cfg is not None else {"agent": "1"}, osinfo, out, polls, exc, execexc, []
    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        if path.endswith("/config"):
            if self.exc == "cfgperm": raise PvePermissionError("geen rechten")
            return self.cfg
        if path.endswith("/get-osinfo"):
            if isinstance(self.osinfo, Exception): raise self.osinfo
            return {"result": self.osinfo or {"id": "debian", "pretty-name": "Debian GNU/Linux 12 (bookworm)"}}
        if path.endswith("/exec-status"):
            self.polls -= 1
            return {"exited": 0} if self.polls > 0 else {"exited": 1, "exitcode": 0, "out-data": self.out}
    def post(self, path, data=None):
        self.calls.append(("POST", path, data))
        if self.execexc: raise self.execexc
        return {"pid": 77}
nosleep = lambda s: None
def run(c, **kw): return vmupdates.check_vm(c, "pve1", 102, inner, guestupdates.parse_output, sleep=nosleep, **kw)

c = C(); r = run(c)
t("success: count, security and os parsed", r["count"] == 3 and r["security"] == 1 and r["pm"] == "apt" and "Debian" in r["os"] and not r["error"])
post = [x for x in c.calls if x[0] == "POST"]
t("exactly one POST: agent/exec with /bin/sh -c <script>", len(post) == 1 and post[0][1] == "/nodes/pve1/qemu/102/agent/exec" and post[0][2]["command"][:2] == ["/bin/sh", "-c"] and post[0][2]["command"][2] == inner)
t("polled until the script was done", sum(1 for x in c.calls if x[1].endswith("exec-status")) == 2)
r = run(C(cfg={"agent": "0"})); t("agent switched off in the VM options: readable error, no exec", "staat uit" in r["error"] and r.get("noagent"))
c = C(cfg={"agent": "0"}); run(c); t("... and nothing was started", not [x for x in c.calls if x[0] == "POST"])
r = run(C(osinfo=PveError("500 QEMU guest agent is not running"))); t("agent not running: readable error", "reageert niet" in r["error"])
r = run(C(osinfo={"id": "mswindows", "pretty-name": "Microsoft Windows 11"})); t("Windows: shown without a count, no error", r["count"] is None and not r["error"] and "Windows" in r["os"])
c = C(osinfo={"id": "mswindows"}); run(c); t("... and no exec", not [x for x in c.calls if x[0] == "POST"])
r = run(C(out="boem\n")); t("no result from the script: error instead of a guess", r["error"] and r["count"] is None)
r = run(C(out="pm=none n=-1 sec=0\nos=Foo\n")); t("unknown package manager: no count, no error", r["count"] is None and not r["error"])
r = run(C(polls=10**6), timeout=0); t("script that never ends: timeout error", "langer dan" in r["error"])
try: run(C(execexc=PvePermissionError("geen rechten: VM.GuestAgent.Unrestricted"))); ok = False
except PvePermissionError: ok = True
t("missing permission on exec is raised to the caller", ok)
r = run(C(exc="cfgperm")); t("no VM.Audit (cannot read config): carries on and works", r["count"] == 3)

# ---- 3. whole check in the demo
app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["guestupdates"]
col.poll_all()
srv = col.cfg["servers"][0]["name"]
store.data["settings"][srv] = {"enabled": True, "port": 22}
guestupdates.check_server(app, srv)
res = store.result(srv)["guests"]
t("vms off (default): no VM in the result", not any(x.get("type") == "qemu" for x in res.values()) and any(x.get("type") == "lxc" for x in res.values()))
store.data["settings"][srv] = {"enabled": True, "port": 22, "vms": True}
guestupdates.check_server(app, srv)
res = store.result(srv)["guests"]
vms = {k: x for k, x in res.items() if x.get("type") == "qemu"}
t("vms on: running VMs of the first server are checked", len(vms) >= 1)
grp = col.group(srv)
running_vms = {str(x["vmid"]) for x in grp["guests"] if x["type"] == "qemu" and x["status"] == "running"}
t("only running VMs, none stopped", set(vms) == running_vms)
if "102" in vms:
    t("VM 102: 6 packages, 2 security, Ubuntu", vms["102"]["count"] == 6 and vms["102"]["security"] == 2 and "Ubuntu" in vms["102"]["os"])
t("containers are still there", sum(1 for x in res.values() if x.get("type") == "lxc") >= 3)
s = guestupdates.summary(srv, 102) if "102" in vms else None
t("summary works for a VM (lists/notify use it)", s is None or s["count"] == 6)
# a VM that stops keeps its last result (marked old); switching VMs off drops them
from app import demo
if "102" in vms:
    demo.STATE["guests"][102]["running"] = False; col.poll_all()
    guestupdates.check_server(app, srv)
    r2 = store.result(srv)["guests"].get("102")
    t("stopped VM: last known result kept, marked stale", r2 and r2.get("stale") and r2["count"] == 6)
    store.data["settings"][srv]["vms"] = False
    guestupdates.check_server(app, srv)
    t("VMs switched off: VM results disappear", "102" not in store.result(srv)["guests"])
    store.data["settings"][srv]["vms"] = True
    demo.STATE["guests"][102]["running"] = True; col.poll_all()
    guestupdates.check_server(app, srv)
# work stats: VMs count when the caller says they exist
valid = {srv: {int(k) for k in res}}
w = guestupdates.work_stats(valid)
t("work_stats counts VMs with updates too", w["containers"] >= 2)

# ---- 3b. own app in a VM (private GitHub repo, version file /opt/routeplanner_version.txt)
apps = guestupdates.describe_apps({"routeplanner": "1.2.0", "noise": "7"}, None, "romio23/routeplanner", None, True)
t("own app: version file named like the repo is matched, noise ignored", len(apps) == 1 and apps[0]["name"] == "routeplanner" and apps[0]["main"])
t("own app: v1.3.0 on GitHub > 1.2.0 in the VM = update", apps[0]["latest"] == "v1.3.0" and apps[0]["update"] is True)
apps = guestupdates.describe_apps({"routeplanner": "1.3.0"}, None, "romio23/routeplanner", None, True)
t("own app: same version = up to date", apps[0]["update"] is False)
apps = guestupdates.describe_apps({"routeplanner": "1.2.0"}, None, None, None, True)
t("no repo set: nothing guessed", apps == [])
store.data["repos"]["{}/110".format(srv)] = "romio23/routeplanner"
guestupdates.check_server(app, srv)
r110 = store.result(srv)["guests"].get("110")
t("VM 110 through the whole check: app update shown", r110 and r110["apps"] and r110["apps"][0]["update"] is True and guestupdates.summary(srv, 110)["app_update"])
# a failed GitHub answer (private repo, no token) is only remembered briefly
guestupdates._gh_cache["x/y"] = (time.time() - 400, None)
calls = []
class R:
    status_code = 404
    def json(self): return {}
guestupdates.requests.get = lambda *a, **k: (calls.append(1), R())[1]
guestupdates.github_latest("x/y", None, False)
t("failed lookup is retried after 5 minutes, not 12 hours", len(calls) >= 1)
guestupdates._gh_cache["x/z"] = (time.time() - 400, "v1")
n0 = len(calls); guestupdates.github_latest("x/z", None, False)
t("a good answer stays cached for hours", len(calls) == n0)

# ---- 4. permissions: right name per Proxmox version
t("exec privilege: Proxmox 9", servers_api.exec_priv("9.0.3") == "VM.GuestAgent.Unrestricted")
t("exec privilege: Proxmox 8", servers_api.exec_priv("8.4.1") == "VM.Monitor")
class PC:
    def get(self, path, params=None):
        if path == "/access/permissions": return {"/": {"Sys.Audit": 1, "VM.Audit": 1}}
        return {"privsep": 1}
r = servers_api.check_permissions(PC(), "u@pve!t", "9.0.3")
o = [x for x in r["perms"] if x["key"] == "vmupdates"][0]
t("permission listed as optional and missing", o["optional"] and not o["ok"] and o["privs"] == ["VM.GuestAgent.Unrestricted"])
t("pveum commands for it", "FleetVmExec" in r["optional_commands"] and "VM.GuestAgent.Unrestricted" in r["optional_commands"] and "--tokens 'u@pve!t'" in r["optional_commands"])
r8 = servers_api.check_permissions(PC(), "u@pve!t", "8.4")
t("Proxmox 8 gets VM.Monitor in the commands", 'FleetVmExec --privs "VM.Monitor"' in r8["optional_commands"])
sys.exit(1 if bad else 0)
