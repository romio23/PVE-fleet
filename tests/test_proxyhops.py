"""PVEF_PROXY_HOPS (security-checked copy of 1.5.5): the client address behind reverse proxies."""
import os, sys, tempfile, logging
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root); logging.disable(logging.CRITICAL)
bad = 0
def t(n, ok):
    global bad
    print(("OK  " if ok else "FOUT"), n, flush=True); bad += 0 if ok else 1
os.environ["PVEF_DATA"] = tempfile.mkdtemp(); os.environ["DEMO"] = "1"
from app import create_app, auth

def peer(hops, xff, addr="10.0.0.9", host="pve.example"):
    if hops is None: os.environ.pop("PVEF_PROXY_HOPS", None)
    else: os.environ["PVEF_PROXY_HOPS"] = hops
    app = create_app(start_collector=False)
    from flask import request, jsonify
    def _who():   # vóór de login-controle van de app, zodat de test geen sessie nodig heeft
        if request.path == "/_who":
            return jsonify(ip=request.remote_addr, local=auth._is_local())
    app.before_request_funcs.setdefault(None, []).insert(0, _who)
    h = {"X-Forwarded-For": xff} if xff else {}
    r = app.test_client().get("/_who", headers=h, environ_base={"REMOTE_ADDR": addr}, base_url="http://" + host).get_json()
    return r["ip"], r["local"]

t("default: header ignored (spoofing impossible)", peer(None, "1.1.1.1, 2.2.2.2")[0] == "10.0.0.9")
t("0: same as default", peer("0", "1.1.1.1")[0] == "10.0.0.9")
t("2 hops (Cloudflare + Traefik): real client is the second from the right", peer("2", "6.6.6.6, 1.1.1.1, 2.2.2.2")[0] == "1.1.1.1")
t("1 hop: last entry", peer("1", "1.1.1.1")[0] == "1.1.1.1")
t("fewer entries than hops: address untouched, not spoofable", peer("2", "1.1.1.1")[0] == "10.0.0.9")
t("a forged loopback address is never 'this computer' (proxy header present)", peer("1", "127.0.0.1", addr="10.0.0.9")[1] is False)
t("loopback browser without headers is still local", peer(None, None, addr="127.0.0.1", host="localhost")[1] is True)
try:
    peer("twee", None); t("garbage value does not crash the start", True)
except ValueError:
    t("garbage value does not crash the start", False)
print("\nAlles OK" if not bad else "\n%d FOUT" % bad); sys.exit(1 if bad else 0)
