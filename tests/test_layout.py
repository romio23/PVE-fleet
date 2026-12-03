"""Customizable overview (1.1.0): the layout is validated, saved on the server and survives a restart."""
import json, logging, os, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

D = tempfile.mkdtemp(); os.environ["PVEF_DATA"] = D; os.environ["DEMO"] = "1"
from app import create_app
from app.settings import SettingsStore, normalize_layout as N

DEFAULT = ["kpis", "trend", "clusters", "alone", "alerts", "backups", "tasks"]
t("default layout", N(None, None) == {"order": DEFAULT, "hidden": []})
t("garbage is ignored", N("x", {"a": 1}) == {"order": DEFAULT, "hidden": []} and N([1, None, {}], [5]) == {"order": DEFAULT, "hidden": []})
t("order within a zone is kept", N(["tasks", "alerts", "backups"], [])["order"][4:] == ["tasks", "alerts", "backups"])
t("a block never leaves its zone", N(["alerts", "clusters", "kpis"], [])["order"] == ["kpis", "clusters", "trend", "alone", "alerts", "backups", "tasks"])
t("missing blocks come back, duplicates and unknown ids vanish", N(["trend", "trend", "nope"], [])["order"] == DEFAULT)
t("hidden: only known blocks, in a fixed order", N([], ["tasks", "trend", "zzz", "trend"])["hidden"] == ["trend", "tasks"])

app = create_app(start_collector=False); app.testing = True
store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
c = app.test_client(); H = {"X-PVEF": "1"}
t("needs login", c.get("/api/layout/overview").status_code == 401 and c.post("/api/layout/overview", json={}, headers=H).status_code == 401)
with c.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
t("default via the API", c.get("/api/layout/overview").get_json() == {"order": DEFAULT, "hidden": []})
r = c.post("/api/layout/overview", json={"order": ["kpis", "clusters", "trend", "alone", "tasks", "alerts", "backups"], "hidden": ["alerts"]}, headers=H)
t("save returns the normalised layout", r.status_code == 200 and r.get_json()["order"][1:4] == ["clusters", "trend", "alone"] and r.get_json()["hidden"] == ["alerts"])
t("read back", c.get("/api/layout/overview").get_json()["hidden"] == ["alerts"])
t("written to settings.json", json.load(open(os.path.join(D, "settings.json")))["layout"]["overview"]["hidden"] == ["alerts"])
t("survives a restart", SettingsStore(D).overview_layout()["order"][1] == "clusters")
t("nonsense body falls back to the default", c.post("/api/layout/overview", data="not json", content_type="text/plain", headers=H).get_json() == {"order": DEFAULT, "hidden": []})
c.post("/api/layout/overview", json={"hidden": ["tasks"]}, headers=H)
t("reset", c.post("/api/layout/overview", json={"reset": True}, headers=H).get_json() == {"order": DEFAULT, "hidden": []})
t("cross-site POST is refused", c.post("/api/layout/overview", json={"hidden": ["tasks"]}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403)
t("overview page loads", b"history.js" in c.get("/").data and b"overview.js" in c.get("/").data)
print("\n%d fout(en)" % bad if bad else "\nAlles OK")
sys.exit(1 if bad else 0)
