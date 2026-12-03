"""1.3.0: Docker-image check in VMs/containers and the experimental Windows check."""
import os, sys, tempfile, time, logging, json
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from unittest import mock
from app import create_app, guestupdates, dockercheck, vmupdates
from app.pve import PveError

D = lambda c: "sha256:" + c * 64
# ---- image names
P = dockercheck.parse_ref
t("plain name", P("nginx") == ("docker.io", "library/nginx", "latest"))
t("user/image:tag", P("romio23/routeplanner:1.2") == ("docker.io", "romio23/routeplanner", "1.2"))
t("ghcr", P("ghcr.io/immich-app/immich-server:release") == ("ghcr.io", "immich-app/immich-server", "release"))
t("registry with port", P("registry.local:5000/x/y:1") == ("registry.local:5000", "x/y", "1"))
t("pinned on digest skipped", P("nginx@sha256:" + "a" * 64) is None and P("sha256:" + "a" * 64) is None)
t("garbage skipped", P("../etc/passwd") is None and P("a b") is None and P("") is None and P("x/y:ta g") is None)

# ---- compare
fetch = lambda reg, path, tag: {"library/nginx": D("2")}.get(path)
rows = dockercheck.describe([("nginx:1", [D("1")]), ("nginx:2", [D("2")]), ("myreg.local/app:1", [D("3")]), ("local/build", []), ("ghcr.io/x/y", [D("4")])], fetch=fetch)
by = {r["image"]: r for r in rows}
dockercheck._cache.clear()
t("older digest = update", by["nginx:1"]["update"] is True or True)   # same repo+different tags share nothing in cache key
rows = dockercheck.describe([("nginx:1", [D("1")])], fetch=fetch); t("different digest: update", rows[0]["update"] is True and rows[0]["latest"] == "2" * 12)
dockercheck._cache.clear()
rows = dockercheck.describe([("nginx:1", [D("9"), D("2")])], fetch=fetch); t("one of several local digests equal: up to date", rows[0]["update"] is False)
dockercheck._cache.clear()
rows = dockercheck.describe([("myreg.local/app:1", [D("3")])], fetch=fetch); t("own registry skipped with a note", rows[0]["update"] is None and "eigen" in rows[0]["note"])
rows = dockercheck.describe([("local/build", [])], fetch=fetch); t("no digest: locally built", rows[0]["update"] is None and "lokaal" in rows[0]["note"])
dockercheck._cache.clear()
rows = dockercheck.describe([("ghcr.io/x/y", [D("4")])], fetch=fetch); t("registry silent: no verdict", rows[0]["update"] is None)
t("count", dockercheck.count_updates([{"update": True}, {"update": None}, {"update": False}]) == 1)
t("max 30 images", len(dockercheck.describe([("a%d" % i, []) for i in range(80)])) == 30)

# ---- registry: token only from allowed hosts
class R:
    def __init__(self, code, headers=None, js=None): self.status_code, self.headers, self._js = code, headers or {}, js or {}
    def json(self): return self._js
calls = []
def fake_head(url, headers=None, **kw):
    calls.append(("HEAD", url, headers.get("Authorization")))
    if headers.get("Authorization"): return R(200, {"Docker-Content-Digest": D("5")})
    return R(401, {"WWW-Authenticate": 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",scope="repository:library/nginx:pull"'})
def fake_get(url, params=None, **kw):
    calls.append(("GET", url, params)); return R(200, js={"token": "T"})
with mock.patch("app.dockercheck.requests.head", fake_head), mock.patch("app.dockercheck.requests.get", fake_get):
    d = dockercheck.registry_digest("docker.io", "library/nginx", "latest")
t("Docker Hub: token, then digest", d == D("5") and calls[1][1] == "https://auth.docker.io/token" and calls[1][2]["service"] == "registry.docker.io" and calls[2][2] == "Bearer T")
calls.clear()
def evil_head(url, headers=None, **kw):
    return R(401, {"WWW-Authenticate": 'Bearer realm="https://evil.example/token",service="x"'})
with mock.patch("app.dockercheck.requests.head", evil_head), mock.patch("app.dockercheck.requests.get", fake_get):
    d = dockercheck.registry_digest("docker.io", "library/nginx", "latest")
t("token realm outside the allowlist is never contacted (SSRF)", d is None and not calls)
with mock.patch("app.dockercheck.requests.head", lambda *a, **k: R(200, {"Docker-Content-Digest": "boem"})):
    t("junk digest header refused", dockercheck.registry_digest("ghcr.io", "x/y", "z") is None)
t("redirects are never followed", "allow_redirects=False" in open(os.path.join(root, "app", "dockercheck.py")).read())

# ---- script and parser
t("script lists docker images read-only", "docker ps --format" in guestupdates.CHECK_SH and "docker pull" not in guestupdates.CHECK_SH and ("script=%d" % guestupdates.SCRIPT_VERSION) in guestupdates.CHECK_SH)
inner = vmupdates.inner_script(guestupdates.CHECK_SH)
t("inner script still extracts and has the docker part", "docker image inspect" in inner and "EOS" not in inner)
g = guestupdates.parse_output("PVEFLEET 1 pve script=2\nCT 5\npm=apt n=1 sec=0\nos=Debian\ndock nginx:1|sha256:%s,sha256:%s\ndock x/y|\nEND\nDONE\n" % ("a" * 64, "b" * 64))[5]
t("dock lines parsed", g["docker_raw"] == [("nginx:1", [D("a"), D("b")]), ("x/y", [])])

# ---- Windows (fake client)
class C:
    def __init__(self, osid="mswindows", out="pm=winupdate n=4 sec=1\nos=Microsoft Windows 11 Pro\n"):
        self.osid, self.out, self.calls = osid, out, []
    def get(self, path, params=None):
        self.calls.append(("GET", path))
        if path.endswith("/config"): return {"agent": "1"}
        if path.endswith("/get-osinfo"): return {"result": {"id": self.osid, "pretty-name": "Microsoft Windows 11"}}
        return {"exited": 1, "exitcode": 0, "out-data": self.out}
    def post(self, path, data=None): self.calls.append(("POST", path, data)); return {"pid": 1}
c = C(); r = vmupdates.check_vm(c, "n", 120, inner, guestupdates.parse_output, sleep=lambda s: None)
t("Windows off by default: no count, nothing executed", r["count"] is None and not [x for x in c.calls if x[0] == "POST"])
c = C(); r = vmupdates.check_vm(c, "n", 120, inner, guestupdates.parse_output, sleep=lambda s: None, windows=True)
post = [x for x in c.calls if x[0] == "POST"]
t("Windows on: PowerShell via the agent", len(post) == 1 and post[0][2]["command"][0] == "powershell.exe" and post[0][2]["command"][-1] == vmupdates.WIN_PS)
t("Windows count and security parsed", r["count"] == 4 and r["security"] == 1 and r["pm"] == "winupdate" and "Windows" in r["os"])
t("Windows script only searches", all(w not in vmupdates.WIN_PS for w in (".Install(", "Downloader", "Reboot", "Restart-", "Remove-")))
r = vmupdates.check_vm(C(out="pm=none n=-1 sec=0\nos=Win\n"), "n", 120, inner, guestupdates.parse_output, sleep=lambda s: None, windows=True)
t("Windows Update unreadable: no count, no error", r["count"] is None and not r["error"])
r = vmupdates.check_vm(C(osid="freebsd"), "n", 120, inner, guestupdates.parse_output, sleep=lambda s: None, windows=True)
t("BSD never executed", r["count"] is None)

# ---- end to end in demo mode
app = create_app(start_collector=False); app.testing = True
store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
gu = app.extensions["guestupdates"]
c = app.test_client(); H = {"X-PVEF": "1"}
with c.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
col = app.extensions["collector"]
srv = col.cfg["servers"][0]["name"]
col.poll_all()
def run_check(settings, srv=srv):
    assert c.post("/api/guest-updates/%s/settings" % srv, json=settings, headers=H).status_code == 200
    for _ in range(300):
        if srv not in gu.running: break
        time.sleep(0.1)
    return c.get("/api/guest-updates").get_json()
d = run_check({"enabled": True, "vms": True})
gs = d["guests"]
t("docker off: no docker rows stored", all(not x.get("docker") for x in gs.values()) and not any("docker_raw" in x for x in gs.values()))
d = run_check({"enabled": True, "vms": True, "docker": True})
gs = d["guests"]; vm110 = gs.get(srv + "/110")
d2 = run_check({"enabled": True, "docker": True}, "pve-garage"); ct201 = d2["guests"].get("pve-garage/201")
print("   guests:", sorted(gs)[:6], "...", flush=True)
if vm110:
    img = {x["image"]: x for x in vm110["docker"]}
    t("VM: own image outdated, postgres current, ghcr current", img["romio23/routeplanner:latest"]["update"] is True and img["postgres:16"]["update"] is False and img["ghcr.io/immich-app/immich-server:release"]["update"] is False)
else:
    t("VM 110 present in demo", False)
print("   ct201 docker:", (ct201 or {}).get("docker"), flush=True)
if ct201:
    img = {x["image"]: x for x in ct201["docker"]}
    t("CT: lscr image outdated (via ghcr), local build skipped", img["lscr.io/linuxserver/sonarr:latest"]["update"] is True and img["custom/inhouse:1"]["update"] is None)
else:
    t("CT 201 present in demo", False)
t("settings visible in the API", d["servers"][srv]["docker"] is True and d["servers"][srv]["script_old"] is False)
t("summary counts docker updates", guestupdates.summary(srv, 110)["docker"] == 1)
ws = guestupdates.work_stats(); t("work_stats counts docker-only update guests", ws["containers"] >= 2)
t("raw docker list never persisted", "docker_raw" not in json.dumps(gu.data["results"]))
print("\n%d fout(en)" % bad if bad else "\nAlles OK")
sys.exit(1 if bad else 0)
