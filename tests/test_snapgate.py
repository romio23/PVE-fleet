"""1.5.6: the migrate pre-check lists snapshots and the last backup of the guest."""
import os, sys, tempfile, logging
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root); logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1
os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, demo

app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["settings"]
store.set_admin("admin", "pw-1234567"); col.poll_all()
cl = app.test_client(); H = {"X-PVEF": "1"}
with cl.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()
g = col.group("cluster-home")
ct = next(x for x in g["guests"] if x["type"] == "lxc" and x["status"] == "running")
url = "/api/migrate-info/cluster-home/%s/lxc/%s" % (ct["node"], ct["vmid"])

r = cl.get(url); j = r.get_json()
t("info loads", r.status_code == 200)
t("snapshots listed, 'current' left out", [x["name"] for x in j["snapshots"]] == ["before-update-oct", "after-install"] or sorted(x["name"] for x in j["snapshots"]) == ["after-install", "before-update-oct"])
t("each snapshot has name, description, time and the Fleet flag", all({"name", "description", "snaptime", "fleet"} <= set(x) for x in j["snapshots"]) and not any(x["fleet"] for x in j["snapshots"]))
t("backup info present", "last_backup" in j and "backup_known" in j)

# a snapshot made by PVE Fleet is recognised
demo.STATE["snaps"][ct["vmid"]].append({"name": "voor-update-20261210-2248", "description": "PVE Fleet, voor pakketupdate", "snaptime": 1})
j = cl.get(url).get_json()
t("PVE Fleet snapshot flagged", [x["fleet"] for x in j["snapshots"] if x["name"] == "voor-update-20261210-2248"] == [True])

# no snapshots: the check stays quiet and does no backup lookup
demo.STATE["snaps"][ct["vmid"]] = []
j = cl.get(url).get_json()
t("no snapshots: empty list, no backup lookup", j["snapshots"] == [] and j["last_backup"] is None and j["backup_known"] is False)

# the backup line comes from the backup list
demo.STATE["snaps"][ct["vmid"]] = [{"name": "x1", "description": "", "snaptime": 5}]
from app import backups
data = backups.collect("cluster-home")
lb = data["latest"].get(str(ct["vmid"]))
j = cl.get(url).get_json()
if lb:
    t("last backup reported with age", j["backup_known"] and j["last_backup"]["ts"] == lb["ctime"] and j["last_backup"]["age_h"] >= 0)
else:
    t("guest without backup: known, none", j["backup_known"] and j["last_backup"] is None)
# unreachable backup storage: not 'none' but unknown
orig = backups.collect
backups.collect = lambda server, force=False: {"latest": {}, "errors": {"storage:syn": "timeout"}}
j = cl.get(url).get_json()
t("storage error: unknown, not 'no backup'", j["last_backup"] is None and j["backup_known"] is False)
backups.collect = lambda server, force=False: (_ for _ in ()).throw(RuntimeError("boom"))
r = cl.get(url)
t("backup lookup failing never blocks the migrate dialog", r.status_code == 200 and r.get_json()["snapshots"])
backups.collect = orig

# deleting through the existing action
r = cl.post("/api/action", json={"action": "delsnapshot", "server": "cluster-home", "node": ct["node"], "type": "lxc", "vmid": ct["vmid"], "params": {"snapname": "x1"}}, headers=H)
t("snapshot delete action still works", r.status_code == 200 and r.get_json().get("upid"))
print("\nAlles OK" if not bad else "\n%d FOUT" % bad); sys.exit(1 if bad else 0)
