"""CPU/RAM trend per node (1.1.0): rrddata -> percentages, thinning, the HTTP API in demo mode, a failing node."""
import logging, os, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1

os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, history as Hs
from app.pve import PveError

# ---- pure helpers
rows = [{"time": 200, "cpu": 0.25, "memused": 8, "memtotal": 16}, {"time": 100, "cpu": 0.5, "memused": 4, "memtotal": 16},
        {"time": 300, "cpu": None, "memused": None, "memtotal": 16}, {"cpu": 0.1}, {"time": 400, "cpu": 0.1, "memused": 4, "memtotal": 0}]
s = Hs.series_from_rrd(rows)
t("rrd -> percentages, sorted by time, rows without time dropped", s["t"] == [100, 200, 300, 400] and s["cpu"] == [50.0, 25.0, None, 10.0]
  and s["mem"] == [25.0, 50.0, None, None])
t("empty or missing rrd", Hs.series_from_rrd(None) == {"t": [], "cpu": [], "mem": []} and Hs.series_from_rrd([])["t"] == [])
big = [[i, float(i % 10), 50.0] for i in range(1000)]
th = Hs.thin(big)
t("thinning keeps the newest time and at most the limit, averages blocks", len(th) <= Hs.MAX_POINTS and th[-1][0] == 999 and abs(sum(r[1] for r in th) / len(th) - 4.5) < 0.6)
t("short series are left alone", Hs.thin(big[:50]) == big[:50])
nones = Hs.thin([[i, None, None] for i in range(500)])
t("blocks with only gaps stay gaps", all(r[1] is None and r[2] is None for r in nones))

# ---- HTTP API in demo mode
app = create_app(start_collector=False); app.testing = True
col = app.extensions["collector"]; store = app.extensions["settings"]; store.set_admin("admin", "pw-1234567")
col.poll_all()
c = app.test_client()
t("needs login", c.get("/api/history").status_code == 401)
with c.session_transaction() as sess:
    sess["user"] = "admin"; sess["stamp"] = store.admin_stamp(); sess["sid"] = store.new_session()
r = c.get("/api/history?tf=hour"); j = r.get_json()
online = sum(1 for g in col.snapshot["_full"] if g["reachable"] for n in g["nodes"] if n["status"] == "online")
t("all online nodes, one series each", r.status_code == 200 and len(j["series"]) == online and online >= 4 and j["tf"] == "hour")
sr = j["series"][0]
t("series: equal lengths, percentages in range", len(sr["t"]) == len(sr["cpu"]) == len(sr["mem"]) > 10
  and all(0 <= v <= 100 for v in sr["cpu"] + sr["mem"] if v is not None))
t("periods differ in span", c.get("/api/history?tf=week").get_json()["series"][0]["t"][0] < sr["t"][0] - 86400)
one = c.get("/api/history?tf=day&server=cluster-home&node=pve-01").get_json()["series"]
t("one node", len(one) == 1 and one[0]["node"] == "pve-01" and one[0]["server"] == "cluster-home")
t("unknown node: empty list, no error", c.get("/api/history?tf=hour&server=cluster-home&node=nope").get_json()["series"] == [])
t("unknown period refused", c.get("/api/history?tf=year").status_code == 400)
t("offline nodes are not asked", all(s_["node"] != "pve-mini" for s_ in j["series"]))

# ---- a node that fails is left out, the others stay
class Flaky:
    def __init__(self, real): self.real = real
    def get(self, path, params=None):
        if "/nodes/pve-02/" in path: raise PveError("500 timeout")
        return self.real.get(path, params)
Hs._cache.clear()
real = col.client
col.client = lambda name: Flaky(real(name))
try:
    got = c.get("/api/history?tf=hour").get_json()["series"]
finally:
    col.client = real
t("a failing node is skipped", got and all(not (x["node"] == "pve-02" and x["server"] == "cluster-home") for x in got) and len(got) == online - 1)
Hs._cache.clear()

# ---- the cache spares Proxmox
calls = []
class Count:
    def __init__(self, real): self.real = real
    def get(self, path, params=None):
        if path.endswith("/rrddata"): calls.append(path)
        return self.real.get(path, params)
col.client = lambda name: Count(real(name))
try:
    c.get("/api/history?tf=hour"); n1 = len(calls); c.get("/api/history?tf=hour"); n2 = len(calls)
finally:
    col.client = real
t("second request within a minute is served from the cache", n1 == online and n2 == n1)

# ---- pages load the script
t("overview and node page load history.js", b"history.js" in c.get("/").data and b"history.js" in c.get("/node/cluster-home/pve-01").data)

print("\n%d fout(en)" % bad if bad else "\nAlles OK")
sys.exit(1 if bad else 0)
