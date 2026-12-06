"""Migrate a guest to another cluster (1.5.0): stop, back-up on a shared storage, restore on the target, start there, source stays stopped."""
import logging, os, sys, tempfile, time
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, restore as R, migrate as M
from app.pve import PveError

R.POLL_SECONDS = 0.3
app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
col.poll_all()
c = app.test_client(); H = {"X-PVEF": "1"}
t("needs login", c.post("/api/migrate/start", json={}, headers=H).status_code == 401)
with c.session_transaction() as s:
    s["user"] = "admin"; s["stamp"] = store.admin_stamp(); s["sid"] = store.new_session()

orig_group, orig_client = col.group, col.client
home = orig_group("cluster-home")
guest = next(x for x in home["guests"] if x["type"] == "lxc" and x["status"] == "running")
snode, svmid = guest["node"], guest["vmid"]
src = orig_client("cluster-home")

class Other:
    """A second cluster that mounts the same NFS share under another name."""
    def __init__(self): self.posts, self.puts, self.guests, self.fail_restore, self.privs, self.warn = [], [], {}, False, None, False
    def get(self, path, params=None):
        if path.endswith("/content"):
            items = src.get("/nodes/{}/storage/synology-nfs/content".format(snode), params or {"content": "backup"})
            return [dict(i, volid="nas-backup:" + R.rel_volid(i["volid"])) for i in items]
        if path == "/cluster/nextid": return "300"
        if path == "/access/permissions":
            if self.privs is None: raise PveError("nope")
            return {"/": {p: 1 for p in self.privs}}
        if path.endswith("/network"): return [{"iface": "vmbr0", "type": "bridge"}, {"iface": "vmbr5", "type": "bridge"}]
        if "/tasks/" in path and path.endswith("/status"):
            return {"status": "stopped", "exitstatus": "ERROR: boom" if (self.fail_restore and "vzrestore" in path) else ("WARNINGS: 1" if self.warn and "vzrestore" in path else "OK")}
        if "/tasks/" in path and path.endswith("/log"): return [{"t": "TASK ERROR: disk full"}] if self.fail_restore else [{"t": "TASK OK"}]
        if path.endswith("/config"): return {"net0": "name=eth0,bridge=vmbr0,ip=dhcp"}
        raise PveError("nope " + path)
    def post(self, path, data=None):
        self.posts.append((path, data))
        return "UPID:o1:0001:0001:0001:{}:300:root@pam:".format("vzrestore" if path.endswith("/lxc") else "vzstart")
    def put(self, path, data=None): self.puts.append((path, data)); return None
other = Other()
grp_other = {"server": "other", "name": "other", "kind": "cluster", "reachable": True, "nodes": [{"name": "o1", "status": "online"}],
             "guests": [{"vmid": 105, "name": "x", "node": "o1", "type": "lxc", "status": "running"}],
             "storage": [{"name": "nas-backup", "node": "o1", "content": "backup", "status": "available", "shared": True, "type": "nfs", "pct": 1, "used": 1, "total": 10},
                         {"name": "local-lvm", "node": "o1", "content": "images,rootdir", "status": "available", "shared": False, "type": "lvmthin", "pct": 1, "used": 1, "total": 100}]}
col.group = lambda s: grp_other if s == "other" else orig_group(s)
col.client = lambda s: other if s == "other" else orig_client(s)
col.cfg["servers"] = list(col.cfg["servers"]) + [{"name": "other"}]

Q = {"server": "cluster-home", "vmid": svmid, "type": "lxc", "target": "other", "node": "o1"}
r = c.get("/api/migrate/prepare", query_string=Q); p = r.get_json()
t("prepare: guest, storages, bridges, free id, shared storage seen by the target", r.status_code == 200 and p["guest"]["status"] == "running"
  and p["storages"][0]["name"] == "local-lvm" and p["bridges"] == ["vmbr0", "vmbr5"] and p["nextid"] == 300 and p["config"]["nets"]
  and any(b["name"] == "synology-nfs" and b["visible"] is True for b in p["backup_storages"]))
t("prepare: same server refused", c.get("/api/migrate/prepare", query_string=dict(Q, target="cluster-home", node=snode)).status_code == 400)
t("prepare: unknown guest", c.get("/api/migrate/prepare", query_string=dict(Q, vmid=99999)).status_code == 404)

body = {"server": "cluster-home", "vmid": svmid, "type": "lxc", "target": "other", "node": "o1", "new_vmid": 300, "storage": "local-lvm",
        "backup_storage": "synology-nfs", "unique": False, "start": True, "nets": {"net0": {"bridge": "vmbr5", "tag": "30"}}}
t("without X-PVEF refused", c.post("/api/migrate/start", json=body).status_code == 400)
t("same server refused", c.post("/api/migrate/start", json=dict(body, target="cluster-home"), headers=H).status_code == 400)
r = c.post("/api/migrate/start", json=dict(body, new_vmid=105), headers=H); t("ID in use on the target refused (never overwrites)", r.status_code == 409 and "overschrijft nooit" in r.get_json()["error"])
t("unknown backup storage refused", c.post("/api/migrate/start", json=dict(body, backup_storage="nope"), headers=H).status_code == 400)
t("unknown disk storage refused", c.post("/api/migrate/start", json=dict(body, storage="nope"), headers=H).status_code == 400)
t("unknown bridge refused", c.post("/api/migrate/start", json=dict(body, nets={"net0": {"bridge": "vmbr99"}}), headers=H).status_code == 400)
t("ID below 100 refused", c.post("/api/migrate/start", json=dict(body, new_vmid=5), headers=H).status_code == 400)
other.privs = ["VM.Allocate"]
r = c.post("/api/migrate/start", json=body, headers=H)
t("missing right on the target is caught BEFORE anything is stopped", r.status_code == 403 and "Datastore.AllocateSpace" in r.get_json()["error"]
  and r.get_json()["commands"] and src.get("/nodes/{}/lxc/{}/status/current".format(snode, svmid))["status"] == "running")
other.privs = None

def wait_job(prefix="m"):
    end = time.time() + 40
    while time.time() < end:
        jobs = [j for j in c.get("/api/restore/jobs").get_json()["jobs"] if j["id"].startswith(prefix)]
        if jobs and jobs[0]["state"] in ("done", "warn", "error"): return jobs[0]
        time.sleep(0.3)
    return jobs[0] if jobs else None

# ---- failing restore: the source is started again
other.fail_restore = True
r = c.post("/api/migrate/start", json=body, headers=H); j0 = r.get_json()
t("start accepted", r.status_code == 200 and j0["ok"])
job = wait_job()
t("restore failure -> error, back-up kept, source started again: %s" % job["message"], job["state"] == "error" and "mislukt" in job["message"] and "weer gestart" in job["message"])
t("source is running again", src.get("/nodes/{}/lxc/{}/status/current".format(snode, svmid))["status"] == "running")
t("the restore was never forced", all("force" not in (d or {}) for _p, d in other.posts))

# ---- the whole way
other.fail_restore = False; other.posts.clear(); other.puts.clear()
time.sleep(1.1)
r = c.post("/api/migrate/start", json=body, headers=H)
t("second start accepted", r.status_code == 200)
t("a second migration of the same guest meanwhile is refused", c.post("/api/migrate/start", json=body, headers=H).status_code == 409)
job = wait_job()
t("migration done: %s" % job["message"], job["state"] == "done" and job["migrate"] and job["from_vmid"] == svmid and "gestart" in job["message"] and "blijft gestopt" in job["message"])
t("source stays stopped", src.get("/nodes/{}/lxc/{}/status/current".format(snode, svmid))["status"] == "stopped")
rp = [d for pth, d in other.posts if pth == "/nodes/o1/lxc"]
t("restore sent to the target: its own storage name, restore=1, same MAC (no unique), no force",
  rp and rp[0]["ostemplate"].startswith("nas-backup:") and rp[0]["restore"] == 1 and "unique" not in rp[0] and "force" not in rp[0] and rp[0]["vmid"] == 300 and rp[0]["start"] == 0)
t("network changed afterwards", other.puts and other.puts[0][0] == "/nodes/o1/lxc/300/config" and "bridge=vmbr5" in other.puts[0][1]["net0"] and "tag=30" in other.puts[0][1]["net0"])
t("and the new guest was started", any(pth == "/nodes/o1/lxc/300/status/start" for pth, _d in other.posts))

# ---- a restore that ends with Proxmox warnings is a success
other.warn = True; other.posts.clear()
r = c.post("/api/migrate/start", json=dict(body, new_vmid=303, start=False, nets={}), headers=H)
job = wait_job()
t("restore with 'WARNINGS: 1' counts as done, with a note: %s" % job["message"], job["state"] == "done" and "waarschuwingen" in job["message"])
other.warn = False

# ---- already stopped source, no start, with unique MAC
other.posts.clear(); other.puts.clear()
body2 = dict(body, new_vmid=301, start=False, unique=True, nets={})
r = c.post("/api/migrate/start", json=body2, headers=H)
job = wait_job()
t("stopped source: done without starting anything", job["state"] == "done" and "gestart" not in job["message"] and "blijft gestopt" in job["message"])
rp = [d for pth, d in other.posts if pth == "/nodes/o1/lxc"]
t("unique MAC when asked, and nothing started", rp and rp[0]["unique"] == 1 and not any(pth.endswith("/status/start") for pth, _d in other.posts))

# ---- the target cannot see the back-up
grp_other["storage"][0]["name"] = "other-share"
orig_find = R.find_on_node
other.posts.clear()
R.find_on_node = lambda *a, **k: None
r = c.post("/api/migrate/start", json=dict(body, new_vmid=302, start=False), headers=H)
job = wait_job()
t("invisible back-up -> clear error, nothing restored", job["state"] == "error" and "kan de nieuwe back-up niet zien" in job["message"]
  and not any(pth == "/nodes/o1/lxc" for pth, _d in other.posts))
R.find_on_node = orig_find
print("FOUT: %d" % bad if bad else "alles OK")
sys.exit(1 if bad else 0)
