"""1.3.0: settings export/import, PVE Fleet self-update notice, guest-agent state."""
import os, sys, tempfile, json, logging
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, selfupdate, guestip, __version__
from unittest import mock

t("version is 1.5.12", __version__ == "1.5.12")
# ---- self-update
t("is_newer", selfupdate.is_newer("v1.4.0", "1.3.0") and selfupdate.is_newer("1.10.0", "1.9.9") and not selfupdate.is_newer("v1.3.0", "1.3.0") and not selfupdate.is_newer("1.2.9", "1.3.0") and not selfupdate.is_newer(None, "1.3.0") and not selfupdate.is_newer("abc", "1.3.0"))
calls = []
def fake(repo, token=None): calls.append((repo, token)); return "v9.0.0", "https://x/r"
with mock.patch.object(selfupdate, "_fetch", fake):
    selfupdate._state.update(at=0.0, tag=None, url=None)
    s = selfupdate.status({"github_token": "tok", "selfupdate_repo": "a/b"})
    t("newer version found, repo and token passed", s["newer"] and s["latest"] == "v9.0.0" and calls == [("a/b", "tok")])
    selfupdate.status({}); t("result is cached", len(calls) == 1)
    s = selfupdate.status({"check_new_version": False}); t("switched off: no result, no request", not s["newer"] and not s["enabled"] and len(calls) == 1)
    s = selfupdate.status({"demo": True}); t("demo: off", not s["enabled"])
    selfupdate._state.update(at=0.0, tag=None, url=None)
    s = selfupdate.status({}, fetch=False); t("fetch=False never asks", len(calls) == 1 and not s["newer"])
with mock.patch.object(selfupdate, "_fetch", lambda r, t=None: (None, None)):
    selfupdate._state.update(at=0.0, tag="v9.0.0", url="u")
    selfupdate._state["at"] = 1.0
    s = selfupdate.status({}); t("failed lookup keeps the earlier answer", s["latest"] == "v9.0.0")

# ---- guest agent state
t("agent_state", guestip.agent_state(None, "live") == "ok" and guestip.agent_state("500 No QEMU guest agent configured", "x") == "off"
  and guestip.agent_state("403 Permission check failed", "x") == "perm" and guestip.agent_state("timeout", "x") == "noresp")

# ---- export / import
app = create_app(start_collector=False); app.testing = True
store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
c = app.test_client(); H = {"X-PVEF": "1"}
t("export needs login", c.get("/api/settings/export").status_code == 401)
with c.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
n = app.extensions["notify"]
n.update({"channels": {"ntfy": {"enabled": True, "server": "https://ntfy.sh", "topic": "SECRET-TOPIC"}}, "events": {"offline": False}})
gu = app.extensions["guestupdates"]
srv = app.extensions["collector"].cfg["servers"][0]["name"]
with gu.lock:
    gu.data.setdefault("settings", {})[srv] = {"enabled": True, "port": 2222, "vms": True, "api_token_like": "NOPE"}
    gu.data.setdefault("repos", {})[srv + "/101"] = "romio23/routeplanner"
r = c.get("/api/settings/export")
raw = r.get_data(as_text=True)
t("export is a download", r.status_code == 200 and "attachment" in r.headers["Content-Disposition"])
t("export holds no secrets", "SECRET-TOPIC" not in raw and "NOPE" not in raw and "pw-1234567" not in raw)
d = json.loads(raw)
t("export content", d["kind"] == "pvefleet-settings" and d["version"] == "1.5.12" and d["guest_updates"]["settings"][srv]["port"] == 2222 and d["guest_updates"]["repos"][srv + "/101"] == "romio23/routeplanner")
# import
t("import needs the header", c.post("/api/settings/import", json=d, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403)
t("wrong file rejected", c.post("/api/settings/import", json={"kind": "x"}, headers=H).status_code == 400)
t("unknown format rejected", c.post("/api/settings/import", json={"kind": "pvefleet-settings", "format": 9}, headers=H).status_code == 400)
d["guest_updates"]["settings"]["ghost"] = {"enabled": True}
d["guest_updates"]["settings"][srv].update(port=99999, windows=1, docker=True)
d["guest_updates"]["schedule"] = {"mode": "daily", "at": "25:99"}
d["notify"]["channels"]["ntfy"]["topic"] = "EVIL"
d["layout"] = {"overview": {"order": ["kpis"], "hidden": ["tasks"]}}
r = c.post("/api/settings/import", json=d, headers=H); j = r.get_json()
t("import ok, unknown server skipped", r.status_code == 200 and any("ghost" in x for x in j["skipped"]) and len(j["done"]) == 3)
with gu.lock:
    cur = gu.data["settings"][srv]
t("bad port ignored, flags coerced, known server kept", cur["port"] == 2222 and cur["windows"] is True and cur["docker"] is True)
t("bad schedule time not applied", gu.data.get("schedule", {}).get("at") != "25:99")
t("secret not overwritten on import", n.cfg["channels"]["ntfy"].get("topic") == "SECRET-TOPIC")
t("layout applied", "tasks" in c.get("/api/layout/overview").get_json()["hidden"])
big = c.post("/api/settings/import", data=b"x" * (300 * 1024), content_type="application/json", headers=H)
t("too large refused", big.status_code == 413)
t("settings page has the card", b"tr-import" in c.get("/settings").data)
print("\n%d fout(en)" % bad if bad else "\nAlles OK")
sys.exit(1 if bad else 0)
