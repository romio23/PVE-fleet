"""Verloop van CPU en RAM per node (uur, dag, week) uit de rrddata van Proxmox.

GET /api/history?tf=hour|day|week            alle online nodes (voor het overzicht)
GET /api/history?tf=...&server=S&node=N      één node (voor de nodepagina)

Per node komt er een reeks met tijdstippen en percentages. De uitkomst wordt kort bewaard, zodat het
verversen van de pagina Proxmox niet telkens zwaar belast.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, current_app, jsonify, request

from .pve import PveError

log = logging.getLogger(__name__)
bp = Blueprint("history", __name__)

TIMEFRAMES = ("hour", "day", "week")
TTL = {"hour": 60, "day": 300, "week": 900}     # seconden dat een uitkomst bruikbaar blijft
MAX_POINTS = 120                                # meer punten tekent het scherm toch niet

_pool = ThreadPoolExecutor(max_workers=6)
_cache = {}
_lock = threading.Lock()


def col():
    return current_app.extensions["collector"]


def thin(rows, limit=MAX_POINTS):
    """Houd hooguit `limit` punten over (gemiddelde per blok), zodat de reactie klein blijft."""
    if len(rows) <= limit:
        return rows
    step = -(-len(rows) // limit)
    out = []
    for i in range(0, len(rows), step):
        blk = rows[i:i + step]
        t = blk[-1][0]
        cpu = [r[1] for r in blk if r[1] is not None]
        mem = [r[2] for r in blk if r[2] is not None]
        out.append([t, sum(cpu) / len(cpu) if cpu else None, sum(mem) / len(mem) if mem else None])
    return out


def series_from_rrd(rrd):
    """rrddata -> {"t": [...], "cpu": [...], "mem": [...]} met percentages (0 tot 100) of None."""
    rows = []
    for r in rrd or []:
        t = r.get("time")
        if t is None:
            continue
        cpu = r.get("cpu")
        used, total = r.get("memused"), r.get("memtotal")
        mem = (100.0 * float(used) / float(total)) if used is not None and total else None
        rows.append([int(t), None if cpu is None else round(100.0 * float(cpu), 2), None if mem is None else round(mem, 2)])
    rows.sort(key=lambda x: x[0])
    rows = thin(rows)
    return {"t": [r[0] for r in rows], "cpu": [r[1] for r in rows], "mem": [r[2] for r in rows]}


def _fetch(c, server, node, tf):
    key = (server, node, tf)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL[tf]:
        return hit[1]
    try:
        data = series_from_rrd(c.get("/nodes/{}/rrddata".format(node), {"timeframe": tf, "cf": "AVERAGE"}))
    except PveError as e:
        log.debug("rrddata %s/%s: %s", server, node, e)
        return None
    with _lock:
        _cache[key] = (time.time(), data)
        if len(_cache) > 400:     # nooit onbeperkt laten groeien (verwijderde servers)
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(k, None)
    return data


def collect(collector, tf, server=None, node=None):
    jobs = []
    with collector.lock:
        groups = list(collector.snapshot.get("_full", []))
    for g in groups:
        if not g.get("reachable") or (server and g["server"] != server):
            continue
        for n in g.get("nodes") or []:
            if n.get("status") != "online" or (node and n["name"] != node):
                continue
            jobs.append((g, n))
    futs = [(g, n, _pool.submit(_fetch, collector.client(g["server"]), g["server"], n["name"], tf)) for g, n in jobs]
    out = []
    for g, n, f in futs:
        try:
            data = f.result(timeout=25)
        except Exception:  # noqa: BLE001
            log.exception("history")
            data = None
        if data and data["t"]:
            out.append({"server": g["server"], "group": g["name"], "node": n["name"], "t": data["t"], "cpu": data["cpu"], "mem": data["mem"]})
    out.sort(key=lambda s: (s["group"], s["node"]))
    return out


@bp.get("/api/history")
def api_history():
    tf = request.args.get("tf", "hour")
    if tf not in TIMEFRAMES:
        return jsonify({"error": "onbekende periode"}), 400
    server = request.args.get("server") or None
    node = request.args.get("node") or None
    return jsonify({"tf": tf, "series": collect(col(), tf, server, node), "now": int(time.time())})
