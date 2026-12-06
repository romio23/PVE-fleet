"""Instellingen exporteren en weer inlezen (alleen beheerders).

Mee gaat: de indeling van het Overzicht, welke meldingen aan staan (zonder sleutels), de update-instellingen per
server, de gekoppelde app-repositories en het schema van de controle.
Nooit mee: API-tokens, wachtwoorden, pincodes, SSH-sleutels, meldingssleutels (Prowl, ntfy-topic, Pushover,
webhook-adres) en de lijst met servers. Servers en geheimen verhuis je met de map `data/` (zie de README).
Inlezen past alleen toe wat bij de huidige servers hoort en overschrijft nooit een geheim.
"""
import json
import re
import time

from flask import Blueprint, Response, abort, current_app, g, jsonify, request

from . import notify, ports
from .settings import normalize_layout

bp = Blueprint("transfer", __name__)
KIND = "pvefleet-settings"
MAX_BYTES = 256 * 1024
PUBLIC_CH_KEYS = {"enabled", "server", "device", "verify_tls"}     # alles wat geen geheim is
GU_SETTING_KEYS = ("enabled", "port", "vms", "windows", "docker")
REPO_RE = re.compile(r"^(?!\.+/)[A-Za-z0-9_.-]+/(?!\.+$)[A-Za-z0-9_.-]+$")      # the same check as the normal repo field
AT_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _version():
    from . import __version__
    return __version__


def _admin():
    if g.get("scope") != "admin":
        abort(403)


def _ext():
    return current_app.extensions


def build_export(settings, notifier, store):
    with notifier.lock:
        ncfg = json.loads(json.dumps(notifier.cfg))
    channels = {}
    for ch, vals in ncfg.get("channels", {}).items():
        secret = set(notify.SECRETS.get(ch, ()))
        channels[ch] = {k: v for k, v in vals.items() if k in PUBLIC_CH_KEYS and k not in secret}
    with store.lock:
        gu = {
            "settings": {s: {k: v[k] for k in GU_SETTING_KEYS if k in v} for s, v in (store.data.get("settings") or {}).items()},
            "repos": dict(store.data.get("repos") or {}),
            "ports": dict(store.data.get("ports") or {}),
            "schedule": json.loads(json.dumps(store.data.get("schedule") or {})),
        }
    return {
        "kind": KIND, "format": 1, "version": _version(), "exported": int(time.time()),
        "layout": {"overview": settings.overview_layout()},
        "notify": {"lang": ncfg.get("lang"), "offline_delay": ncfg.get("offline_delay"),
                   "events": ncfg.get("events"), "channels": channels},
        "guest_updates": gu,
    }


def apply_import(data, settings, notifier, store, server_names):
    """Past de inhoud toe. Geeft {'done': [...], 'skipped': [...]} met leesbare regels."""
    if not isinstance(data, dict) or data.get("kind") != KIND:
        raise ValueError("Dit is geen exportbestand van PVE Fleet.")
    if data.get("format") != 1:
        raise ValueError("Dit exportbestand heeft een onbekende versie.")
    done, skipped = [], []
    lay = ((data.get("layout") or {}).get("overview")) or None
    if isinstance(lay, dict):
        l = settings.set_overview_layout(lay.get("order"), lay.get("hidden"))
        done.append("Indeling van het Overzicht ({} blokken verborgen)".format(len(l["hidden"])))
    nt = data.get("notify")
    if isinstance(nt, dict):
        body = {"events": nt.get("events") if isinstance(nt.get("events"), dict) else {}}
        if nt.get("lang") in notify.T:
            body["lang"] = nt["lang"]
        if nt.get("offline_delay") is not None:
            body["offline_delay"] = nt["offline_delay"]
        chs = {}
        for ch, vals in (nt.get("channels") or {}).items():
            if ch in notify.CHANNELS and isinstance(vals, dict):
                chs[ch] = {k: v for k, v in vals.items() if k in PUBLIC_CH_KEYS}   # nooit een geheim overschrijven
        body["channels"] = chs
        notifier.update(body)
        done.append("Meldingen (welke aan staan; sleutels blijven zoals ze waren)")
    gu = data.get("guest_updates")
    if isinstance(gu, dict):
        n_set = n_repo = n_port = 0
        with store.lock:
            for s, vals in (gu.get("settings") or {}).items():
                if s not in server_names:
                    skipped.append("Update-instellingen voor onbekende server '{}'".format(str(s)[:40]))
                    continue
                if isinstance(vals, dict):
                    cur = store.data["settings"].setdefault(s, {})
                    for k in GU_SETTING_KEYS:
                        if k not in vals:
                            continue
                        if k == "port":
                            if isinstance(vals[k], int) and not isinstance(vals[k], bool) and 1 <= vals[k] <= 65535:
                                cur[k] = vals[k]
                        else:
                            cur[k] = bool(vals[k])
                    n_set += 1
            for key, repo in (gu.get("repos") or {}).items():
                srv = str(key).split("/")[0]
                if srv in server_names and isinstance(repo, str) and REPO_RE.match(repo):
                    store.data["repos"][str(key)[:80]] = repo
                    n_repo += 1
                elif srv not in server_names:
                    skipped.append("App-repository voor onbekende server '{}'".format(srv[:40]))
            for key, val in (gu.get("ports") or {}).items():
                srv = str(key).split("/")[0]
                if srv not in server_names or not isinstance(val, dict):
                    continue
                c, err = ports.clean(val.get("port"), val.get("scheme"), val.get("path"))
                if c and re.match(r"^[A-Za-z0-9_.-]{1,64}/\d{1,9}$", str(key)):
                    store.data.setdefault("ports", {})[str(key)] = c
                    n_port += 1
            sc = gu.get("schedule")
            if isinstance(sc, dict):
                new = {}
                if sc.get("mode") == "daily" and AT_RE.match(str(sc.get("at") or "")):
                    new = {"mode": "daily", "at": sc["at"]}
                elif sc.get("mode") == "interval" and isinstance(sc.get("hours"), (int, float)) and not isinstance(sc.get("hours"), bool):
                    new = {"mode": "interval", "hours": max(0.25, min(168.0, float(sc["hours"])))}
                if new or not sc:
                    store.data["schedule"] = new
        store.save()
        done.append("Updatecontrole: {} servers, {} app-repositories, {} poorten, schema".format(n_set, n_repo, n_port))
    return {"done": done, "skipped": skipped}


@bp.get("/api/settings/export")
def api_export():
    _admin()
    ex = _ext()
    data = build_export(ex["settings"], ex["notify"], ex["guestupdates"])
    name = "pvefleet-instellingen-{}.json".format(time.strftime("%Y%m%d"))
    return Response(json.dumps(data, indent=1, ensure_ascii=False), mimetype="application/json",
                    headers={"Content-Disposition": 'attachment; filename="{}"'.format(name), "Cache-Control": "no-store"})


@bp.post("/api/settings/import")
def api_import():
    _admin()
    if request.content_length and request.content_length > MAX_BYTES:
        return jsonify({"error": "Het bestand is te groot."}), 413
    data = request.get_json(silent=True)
    ex = _ext()
    names = {s["name"] for s in ex["collector"].cfg["servers"]}
    try:
        res = apply_import(data, ex["settings"], ex["notify"], ex["guestupdates"], names)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(res)
