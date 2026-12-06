"""1.4.0: web port of an app in a VM/container: IP address becomes a link."""
import os, sys, tempfile, json, logging, subprocess
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root); logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1
os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, ports, guestupdates

c, e = ports.clean, None
t("clean ok", c(8080, "http", "")[0] == {"port": 8080, "scheme": "http", "path": ""} and c("443", "HTTPS", "/admin")[0]["scheme"] == "https")
t("clean refuses", all(c(*a)[0] is None for a in [(0, "http", ""), (70000, "http", ""), ("x", "http", ""), (80, "ftp", ""), (80, "http", "admin"), (80, "http", "/a b"), (80, "http", "/../x?y=1"), (80, "http", "/" + "a" * 80)]))
t("javascript: scheme impossible", c(80, "javascript:alert(1)//", "")[0] is None)

# the bundled table
db = json.load(open(os.path.join(root, "app", "data", "community_ports.json")))
t("table has the known apps", db["homeassistant"] == ["http", 8123, ""] and db["pihole"][2] == "/admin" and len(db) > 300)
t("every entry passes the same validation", all(ports.clean(v[1], v[0], v[2])[0] for v in db.values()))

app = create_app(start_collector=False); app.testing = True
store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
gu = app.extensions["guestupdates"]
cl = app.test_client(); H = {"X-PVEF": "1"}
t("setting a port needs login", cl.post("/api/guest-updates/port", json={}, headers=H).status_code in (401, 403))
with cl.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
with gu.lock:
    gu.data["results"] = {"pve-a": {"guests": {"105": {"slug": "homeassistant"}, "106": {"slug": "unknown-thing"}, "107": {}}}}
t("script port found by slug", ports.web(gu, "pve-a", 105) == {"port": 8123, "scheme": "http", "path": "", "src": "script"})
t("no slug / unknown slug: nothing", ports.web(gu, "pve-a", 106) is None and ports.web(gu, "pve-a", 107) is None and ports.web(None, "x", 1) is None)
r = cl.post("/api/guest-updates/port", json={"server": "pve-a", "vmid": "105", "port": "9000", "scheme": "https", "path": "/ui"}, headers=H)
t("own port saved and wins over the script", r.status_code == 200 and ports.web(gu, "pve-a", 105) == {"port": 9000, "scheme": "https", "path": "/ui", "src": "own"})
t("own port works without any check result", cl.post("/api/guest-updates/port", json={"server": "pve-a", "vmid": "300", "port": 81}, headers=H).status_code == 200 and ports.web(gu, "pve-a", 300)["port"] == 81)
for bodyj in ({"server": "pve-a", "vmid": "105", "port": "99999"}, {"server": "pve-a", "vmid": "105", "port": "80", "path": "x"}, {"server": "../x", "vmid": "1", "port": "80"}, {"server": "pve-a", "vmid": "a", "port": "80"}):
    t("refused: %s" % bodyj, cl.post("/api/guest-updates/port", json=bodyj, headers=H).status_code == 400)
cl.post("/api/guest-updates/port", json={"server": "pve-a", "vmid": "105", "port": ""}, headers=H)
t("empty port removes it again", ports.web(gu, "pve-a", 105)["src"] == "script")
t("survives a restart (file)", json.load(open(gu.path))["ports"]["pve-a/300"]["port"] == 81)
# in the API rows
col = app.extensions["collector"]; col.poll_all()
rows = cl.get("/api/vms").get_json()["vms"]
t("rows carry the web key", rows and all("web" in r for r in rows))
# export / import
exp = cl.get("/api/settings/export").get_json()
t("export holds the ports", exp["guest_updates"]["ports"]["pve-a/300"]["port"] == 81)
# JS: url building (node)
js = r'''
global.window = global; global.document = {addEventListener(){}, getElementById(){return null}, querySelector(){return null}};
const src = require("fs").readFileSync(process.argv[2], "utf8");
let PF; try { PF = new Function("window", "document", src + "; return PF;")(global, global.document); } catch (e) { console.log("ERR " + e); process.exit(0); }
const out = [
 PF.webUrl(["fe80::1", "192.168.1.5"], {scheme: "http", port: 8123, path: ""}),
 PF.webUrl(["2001:db8::5"], {scheme: "https", port: 8443, path: "/x"}),
 PF.webUrl(["10.0.0.1"], {scheme: "javascript", port: 80, path: ""}),
 PF.webUrl(["10.0.0.1"], {scheme: "http", port: 0, path: ""}),
 PF.webUrl(["10.0.0.1"], {scheme: "http", port: 80, path: "//evil"}),
 PF.webUrl([], {scheme: "http", port: 80, path: ""}),
 PF.webUrl(["10.0.0.1"], null),
 PF.ipCell(["10.0.0.1"], "live", {scheme: "http", port: 8123, path: "", src: "script"}, true),
 PF.ipCell(["10.0.0.1"], "live", {scheme: "http", port: 8123, path: ""}, false),
];
console.log(JSON.stringify(out));
'''
open(os.path.join(tempfile.mkdtemp(), "x.js"), "w").write(js)
jp = os.path.join(tempfile.mkdtemp(), "x.cjs"); open(jp, "w").write(js)
o = subprocess.run(["node", jp, os.path.join(root, "app", "static", "js", "common.js")], capture_output=True, text=True).stdout.strip()
try:
    r = json.loads(o)
    t("JS: prefers IPv4, brackets IPv6", r[0] == "http://192.168.1.5:8123" and r[1] == "https://[2001:db8::5]:8443/x")
    t("JS: bad scheme/port/path/no ip -> no link", r[2] is None and r[3] is None and r[4] == "http://10.0.0.1:80//evil" and r[5] is None and r[6] is None)
    t("JS: running guest gets a safe link, stopped one does not", 'href="http://10.0.0.1:8123"' in r[7] and 'rel="noopener noreferrer"' in r[7] and "href" not in r[8])
except Exception:
    t("JS test ran: " + o[:200], False)
print("\n%d fout(en)" % bad if bad else "\nAlles OK"); sys.exit(1 if bad else 0)
