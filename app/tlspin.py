"""Certificate pinning for Proxmox connections.

Proxmox uses a self-signed certificate by default, so most installs run with verify_ssl off. That
leaves the API token, the root password and the 2FA code open to anyone who can intercept traffic
on the network. A pinned SHA-256 fingerprint (Proxmox: Node > Certificates, or
`pvenode cert info`) fixes that without needing a CA: the connection is refused unless the server
presents exactly that certificate.
"""
import hashlib
import hmac
import re
import socket
import ssl

import requests
from requests.adapters import HTTPAdapter

_HEX = re.compile(r"^[0-9a-f]{64}$")


def normalize(value):
    """'AA:BB:..' / 'aabb..' -> 64 lowercase hex characters. '' when empty; ValueError when invalid."""
    v = re.sub(r"[\s:]", "", str(value or "")).lower()
    if not v:
        return ""
    if not _HEX.match(v):
        raise ValueError("vingerafdruk: SHA-256 als 64 hex-tekens (bijv. AA:BB:CC:...)")
    return v


class _PinAdapter(HTTPAdapter):
    def __init__(self, pin, **kw):
        self._pin = pin
        super().__init__(**kw)

    def init_poolmanager(self, *args, **kw):
        kw["assert_fingerprint"] = self._pin    # urllib3 checks it on every new TLS connection
        super().init_poolmanager(*args, **kw)


def session(pin=None):
    """requests.Session for a Proxmox host; with a pin, only that exact certificate is accepted."""
    s = requests.Session()
    s.trust_env = False      # no system proxy for servers on your own network
    if pin:
        s.mount("https://", _PinAdapter(pin))
    return s


def connect_socket(host, port, pin, timeout=10):
    """TLS socket to host:port that is verified against the pin *before* anything is sent on it.

    For websockets: the handshake carries the API token or root ticket as a header, so the check
    must happen first; the socket is then handed to websocket-client as ready-made."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE        # the pin replaces CA checking
    raw = socket.create_connection((host, port), timeout=timeout)
    try:
        s = ctx.wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise
    der = s.getpeercert(binary_form=True)
    if not der or not hmac.compare_digest(hashlib.sha256(der).hexdigest(), pin):
        s.close()
        raise ConnectionError("het certificaat van Proxmox komt niet overeen met de vingerafdruk")
    return s
