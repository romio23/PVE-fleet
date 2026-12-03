"""SSH host keys of the nodes: never trusted automatically.

Earlier versions remembered the key of a node the first time they connected (trust on first use).
Whoever sat between PVE Fleet and the node during that first connection could then pose as the node
for good, and get the commands PVE Fleet sends there: upgrades, deploys, console shells.

Now a node whose key is not known yet is refused. The key and its fingerprint are kept as *pending*
and shown to the administrator, who compares the fingerprint with the node itself
(`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and then trusts it. Only that exact key is then
written to data/ssh/known_hosts. Keys that were already there stay trusted.
"""
import base64
import hashlib
import hmac
import os
import threading
import time

import paramiko
from flask import Blueprint, current_app, g, jsonify, request

from .pve import PveError

bp = Blueprint("sshtrust", __name__)
PENDING = {}          # host as paramiko names it -> {"key", "fp", "seen"}
MAX_PENDING = 50
TTL = 3600
_lock = threading.Lock()


class HostKeyUnknown(PveError):
    """The node presented an SSH host key that has not been trusted yet."""


def fingerprint(key):
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def _prune(now):
    for h in [h for h, v in PENDING.items() if now - v["seen"] > TTL]:
        del PENDING[h]


class RefusePolicy(paramiko.MissingHostKeyPolicy):
    """For paramiko: an unknown host key is not accepted, only remembered as pending."""

    def missing_host_key(self, client, hostname, key):
        fp, now = fingerprint(key), time.time()
        with _lock:
            _prune(now)
            if hostname in PENDING or len(PENDING) < MAX_PENDING:
                PENDING[hostname] = {"key": key, "fp": fp, "seen": now}
        raise HostKeyUnknown(
            "de SSH-hostsleutel van {} is nog niet vertrouwd (vingerafdruk {}). Vergelijk die met de node "
            "(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub) en klik bovenaan de pagina op Vertrouwen.".format(hostname, fp))


def pending():
    now = time.time()
    with _lock:
        _prune(now)
        return [{"host": h, "fp": v["fp"], "type": v["key"].get_name(), "seen": int(v["seen"])}
                for h, v in sorted(PENDING.items())]


def trust(path, host, fp):
    """Trust the pending key of `host`, but only if its fingerprint is the one the administrator saw."""
    with _lock:
        entry = PENDING.get(host)
        if not entry or not hmac.compare_digest(entry["fp"], str(fp or "").strip()):
            raise ValueError("Deze sleutel is niet (meer) in afwachting; probeer de verbinding opnieuw.")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        hk = paramiko.HostKeys()
        if os.path.exists(path):
            hk.load(path)
        hk.add(host, entry["key"].get_name(), entry["key"])
        hk.save(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        del PENDING[host]


def dismiss(host):
    with _lock:
        return PENDING.pop(host, None) is not None


def known_hosts_path():
    return os.path.join(current_app.config["PVEF_DATA"], "ssh", "known_hosts")


def _admin_only():
    if g.get("scope") != "admin":
        return jsonify({"error": "alleen voor beheerder"}), 403
    return None


@bp.get("/api/ssh/pending")
def api_pending():
    return _admin_only() or jsonify({"pending": pending()})


@bp.post("/api/ssh/trust")
def api_trust():
    bad = _admin_only()
    if bad:
        return bad
    body = request.get_json(silent=True) or {}
    host, fp = str(body.get("host", "")), str(body.get("fingerprint", ""))
    try:
        trust(known_hosts_path(), host, fp)
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    from .actions import audit
    audit({"who": g.who, "action": "ssh_trust", "ok": True, "label": "SSH-hostsleutel vertrouwd: {} ({})".format(host, fp)})
    return jsonify({"ok": True})


@bp.post("/api/ssh/dismiss")
def api_dismiss():
    bad = _admin_only()
    if bad:
        return bad
    return jsonify({"ok": dismiss(str((request.get_json(silent=True) or {}).get("host", "")))})
