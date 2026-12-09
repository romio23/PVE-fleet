"""Failed backups must not drop out of the task list (that made the same failure show up, and be announced, again and again)."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.collector import Collector
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n); bad += 0 if ok else 1
now = time.time()
others = [{"type": "qmstart", "starttime": now - i} for i in range(120)]
old_fail = {"type": "vzdump", "id": "113", "starttime": now - 7200, "status": "ERROR"}
ancient = {"type": "vzdump", "id": "9", "starttime": now - 3 * 86400, "status": "ERROR"}
r = Collector._pick_tasks(others + [old_fail, ancient])
t("a 2-hour-old failed backup stays in view even among 120 newer tasks", old_fail in r)
t("tasks older than 24 hours do not", ancient not in r)
t("40 newest others are kept, in time order", [x for x in r if x["type"] == "qmstart"] == others[:40])
t("unsorted input does not matter", Collector._pick_tasks(list(reversed(others + [old_fail]))) == Collector._pick_tasks(others + [old_fail]))
print("FOUT: %d" % bad if bad else "alles OK"); sys.exit(1 if bad else 0)
