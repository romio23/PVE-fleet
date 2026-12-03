"""Staat er een nieuwere versie van PVE Fleet zelf op GitHub?

GET /api/selfupdate (alleen beheerders) -> {current, latest, newer, url, checked}
Alleen kijken en melden: bijwerken doe je zelf met `sh update.sh` (op de Synology `sudo sh update.sh`).
De uitkomst wordt 6 uur onthouden; een mislukte vraag maar 15 minuten. Uitzetten kan met
`check_new_version: false` in config.yml. Een andere repository: `selfupdate_repo: eigenaar/naam`.
"""
import logging
import re
import threading
import time

import requests
from flask import Blueprint, abort, current_app, g, jsonify


log = logging.getLogger(__name__)


def _version():
    from . import __version__
    return __version__

bp = Blueprint("selfupdate", __name__)

DEFAULT_REPO = "romio23/PVE-fleet"
TTL_OK, TTL_FAIL = 6 * 3600, 900
_state = {"at": 0.0, "tag": None, "url": None, "busy": False}
_lock = threading.Lock()


def _key(v):
    return tuple(int(x) for x in re.findall(r"\d+", re.sub(r"^v", "", (v or "").strip(), flags=re.I))[:4])


def is_newer(latest, current):
    a, b = _key(latest), _key(current)
    return bool(a and b and a > b)


def _fetch(repo, token=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "pve-fleet"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        r = requests.get("https://api.github.com/repos/{}/releases/latest".format(repo), headers=headers, timeout=10)
        if r.status_code == 200:
            j = r.json() or {}
            return j.get("tag_name"), j.get("html_url")
        if r.status_code == 404:
            r = requests.get("https://api.github.com/repos/{}/tags".format(repo), headers=headers, timeout=10, params={"per_page": 1})
            if r.status_code == 200 and r.json():
                tag = r.json()[0].get("name")
                return tag, "https://github.com/{}/releases/tag/{}".format(repo, tag)
    except requests.RequestException as e:
        log.info("GitHub (PVE Fleet-versie): %s", e)
    return None, None


def status(cfg, fetch=True):
    """Geeft {current, latest, newer, url, checked}. Met fetch=False wordt alleen de onthouden uitkomst gebruikt."""
    enabled = cfg.get("check_new_version", True) is not False and not cfg.get("demo")
    out = {"current": _version(), "latest": None, "newer": False, "url": None, "checked": None, "enabled": enabled}
    if not enabled:
        return out
    now = time.time()
    with _lock:
        age = now - _state["at"]
        ttl = TTL_OK if _state["tag"] else TTL_FAIL
        if fetch and age >= ttl:
            _state["at"] = now           # andere aanvragen wachten niet, ze gebruiken de oude uitkomst
            do = True
        else:
            do = False
    if do:
        tag, url = _fetch(cfg.get("selfupdate_repo") or DEFAULT_REPO, cfg.get("github_token"))
        with _lock:
            if tag or not _state["tag"]:
                _state.update(tag=tag, url=url)
            _state["at"] = time.time()
    with _lock:
        out.update(latest=_state["tag"], url=_state["url"], checked=_state["at"] or None)
    out["newer"] = is_newer(out["latest"], _version())
    return out


def refresh_async(cfg):
    """Op de achtergrond verversen (voor de melding), zonder de poll te vertragen."""
    with _lock:
        if _state["busy"] or time.time() - _state["at"] < (TTL_OK if _state["tag"] else TTL_FAIL):
            return
        _state["busy"] = True

    def run():
        try:
            status(cfg, fetch=True)
        finally:
            with _lock:
                _state["busy"] = False
    threading.Thread(target=run, daemon=True).start()


@bp.get("/api/selfupdate")
def api_selfupdate():
    if g.get("scope") != "admin":
        abort(403)
    return jsonify(status(current_app.extensions["collector"].cfg))
