"""Web address (port) of the app in a VM or container, so the IP address can be a link.

Sources, first one that applies:
  own   - what you filled in for this guest (data/guest_updates.json, "ports")
  script - the default address of the community-scripts container script (app/data/community_ports.json, made with
           tools/build_community_ports.py). A port changed after installation is not seen; fill in your own then.
"""
import json
import logging
import os
import re

log = logging.getLogger(__name__)
PATH_RE = re.compile(r"^/[A-Za-z0-9._~/-]{0,60}$")
_db = {}


def _script_db():
    if "d" not in _db:
        try:
            with open(os.path.join(os.path.dirname(__file__), "data", "community_ports.json"), encoding="utf-8") as fh:
                d = json.load(fh)
            _db["d"] = d if isinstance(d, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("app/data/community_ports.json missing or unreadable (%s): no default ports for community-scripts apps", e)
            _db["d"] = {}
    return _db["d"]


def clean(port, scheme, path):
    """Validates what a user typed. Returns (dict, None) or (None, error)."""
    try:
        p = int(str(port).strip())
    except ValueError:
        return None, "De poort moet een getal zijn tussen 1 en 65535."
    if not 1 <= p <= 65535:
        return None, "De poort moet een getal zijn tussen 1 en 65535."
    scheme = str(scheme or "http").lower()
    if scheme not in ("http", "https"):
        return None, "Kies http of https."
    path = str(path or "").strip()
    if path in ("", "/"):
        path = ""
    elif not PATH_RE.match(path):
        return None, "Het pad moet beginnen met / en mag alleen letters, cijfers en . _ ~ / - bevatten."
    return {"port": p, "scheme": scheme, "path": path}, None


def web(store, server, vmid):
    """{"scheme","port","path","src"} of None. store: the guestupdates store (may be None)."""
    if store is None:
        return None
    own = (store.data.get("ports") or {}).get("{}/{}".format(server, vmid))
    if isinstance(own, dict):
        c, err = clean(own.get("port"), own.get("scheme"), own.get("path"))
        if c:
            c["src"] = "own"
            return c
    gres = (store.result(server).get("guests") or {}).get(str(vmid)) or {}
    hit = _script_db().get((gres.get("slug") or "").lower())
    if hit and len(hit) == 3:
        c, err = clean(hit[1], hit[0], hit[2])
        if c:
            c["src"] = "script"
            return c
    return None
