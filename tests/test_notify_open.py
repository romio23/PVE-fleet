"""Notifications (1.1.1): a new app version is announced, 'send open updates now' and honest warnings."""
import json, os, sys, tempfile, threading, time, logging
from http.server import BaseHTTPRequestHandler, HTTPServer
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

GOT = []
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        GOT.append({"path": self.path, "body": self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()})
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
srv = HTTPServer(("127.0.0.1", 0), H); base = "http://127.0.0.1:%d" % srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, notify, guestupdates
app = create_app(start_collector=False); app.testing = True
n = app.extensions["notify"]; store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")

def sent(): time.sleep(0.4); return [json.loads(g["body"]) for g in GOT if g["path"] == "/ev"]
def snap(groups): return {"ready": True, "demo": False, "alerts": [], "_full": list(groups)}
CT = {"103": {"count": 0, "app_update": True, "app_latest": "1.2.0"}, "100": {"count": 1, "app_update": False}}
def fake(server, vmid): return dict(CT[str(vmid)], security=0, error=None, stale=False) if str(vmid) in CT else None
guestupdates.summary = fake
def grp(*ids): return {"server": "c1", "name": "c1", "reachable": True, "nodes": [], "guests": [{"type": "lxc", "vmid": i, "name": "ct" + str(i)} for i in ids]}

# ---- 1. nothing configured: honest answers
r = n.summary_now([grp(103, 100)])
t("no channel on: says so", r["ok"] is False and "kanaal" in r["error"])
n.update({"channels": {"webhook": {"enabled": True, "url": base + "/ev"}}, "events": {"updates": False}})
r = n.summary_now([grp(103, 100)])
t("event off: says so", r["ok"] is False and "Nieuwe updates" in r["error"])
n.update({"events": {"updates": True}})
r = n.summary_now([grp()]); t("nothing open: sent False, nothing delivered", r == {"ok": True, "sent": False, "count": 0} and sent() == [])

# ---- 2. open updates now: everything that is open, also what was known
GOT.clear(); n.state = None; n.seeded = False
n.observe(snap([grp(103, 100)])); t("seeding is silent", sent() == [])
r = n.summary_now([grp(103, 100)]); s = sent()
t("summary lists both containers, with the app version", r["ok"] and r["sent"] and r["count"] == 2 and len(s) == 1 and "103" in s[0]["message"] and "1.2.0" in s[0]["message"] and "100" in s[0]["message"] and "open" in s[0]["title"].lower())

# ---- 3. a new app version is announced, the same one is not
n.observe(snap([grp(103, 100)])); t("same state: nothing more", len(sent()) == 1)
CT["103"]["app_latest"] = "1.3.0"
n.observe(snap([grp(103, 100)])); s = sent()
t("new version of the same app: announced with the version", len(s) == 2 and "103" in s[1]["message"] and "1.3.0" in s[1]["message"])
n.observe(snap([grp(103, 100)])); t("... once", len(sent()) == 2)
CT["103"]["app_latest"] = ""
n.observe(snap([grp(103, 100)])); t("version unknown: no message", len(sent()) == 2)

# ---- 4. old state files (without app_latest) do not trigger a repeat
n.state = {"updates": {"ct:c1:103": {"count": 0, "security": 0, "app": True}, "ct:c1:100": {"count": 1, "security": 0, "app": False}}, "reboot": {}}
CT["103"]["app_latest"] = "1.3.0"
n.observe(snap([grp(103, 100)])); t("old state: the known update is not announced again", len(sent()) == 2)
CT["103"]["app_latest"] = "1.4.0"
n.observe(snap([grp(103, 100)])); t("... but the next version is", len(sent()) == 3)

# ---- 5. the HTTP endpoint
c = app.test_client(); H_ = {"X-PVEF": "1"}
t("needs login", c.post("/api/notify/summary", json={}, headers=H_).status_code in (401, 403))
with c.session_transaction() as sess:
    sess["user"] = "admin"; sess["stamp"] = store.admin_stamp(); sess["sid"] = store.new_session()
r = c.post("/api/notify/summary", json={}, headers=H_)
t("endpoint answers (demo cluster has no real snapshot)", r.status_code == 200 and "ok" in r.get_json())
t("page offers the button", b"notifications.js" in c.get("/notifications").data)
print("\n%d fout(en)" % bad if bad else "\nAlles OK")
sys.exit(1 if bad else 0)
