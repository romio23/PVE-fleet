"""Certificate pinning: only the pinned certificate is accepted (HTTPS API and console websocket).
Uses a throw-away self-signed certificate and a local TLS server; nothing leaves this computer.
Run: python tests/test_tlspin.py"""
import datetime, hashlib, http.server, os, ssl, sys, tempfile, threading
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from app import config as config_mod, tlspin
from app.pve import PveClient, PveError

bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FAIL"), n, extra if not ok else ""); bad += 0 if ok else 1

def make_cert(d, cn):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    cf, kf = os.path.join(d, cn + ".crt"), os.path.join(d, cn + ".key")
    open(cf, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
    open(kf, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cf, kf, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"data": {"version": "8.2"}}'
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

d = tempfile.mkdtemp(prefix="pvef-pin-")
cf, kf, good_fp = make_cert(d, "node-a")
_, _, other_fp = make_cert(d, "node-b")
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cf, kf)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

# normalize
upper = ":".join(good_fp[i:i + 2] for i in range(0, 64, 2)).upper()
t("normalize accepts AA:BB:.. form", tlspin.normalize(upper) == good_fp)
t("normalize: empty stays empty", tlspin.normalize("") == "" and tlspin.normalize(None) == "")
for badv in ("xyz", good_fp[:-2], good_fp + "00"):
    try:
        tlspin.normalize(badv); t("normalize rejects %r" % badv[:10], False)
    except ValueError:
        t("normalize rejects %r" % badv[:10], True)

# config
base = {"name": "pve", "host": "127.0.0.1", "token_id": "u@pve!t", "token_secret": "s"}
t("config keeps a valid fingerprint (normalized)", config_mod.parse_server(dict(base, fingerprint=upper))["fingerprint"] == good_fp)
t("config: no fingerprint -> empty", config_mod.parse_server(dict(base))["fingerprint"] == "")
try:
    config_mod.parse_server(dict(base, fingerprint="not-a-hash")); t("config rejects an invalid fingerprint", False)
except config_mod.ConfigError:
    t("config rejects an invalid fingerprint", True)
t("fingerprint survives saving to config.yml", config_mod._server_to_yaml(config_mod.parse_server(dict(base, fingerprint=upper)))["fingerprint"] == good_fp)

# HTTPS API
def get(fp):
    return PveClient(["127.0.0.1"], "u@pve!t", "s", port=port, verify_ssl=False, timeout=5, fingerprint=fp).get("/version")
t("no pin: unverified (previous behaviour) still works", get(None) == {"version": "8.2"})
t("correct pin: accepted", get(good_fp) == {"version": "8.2"})
try:
    get(other_fp); t("wrong pin: refused", False)
except PveError:
    t("wrong pin: refused", True)
c = PveClient(["127.0.0.1"], "u@pve!t", "s", port=port, verify_ssl=True, fingerprint=good_fp, timeout=5)
t("a pin replaces CA checking (self-signed cert is fine when pinned)", c.get("/version") == {"version": "8.2"})

# websocket socket: verified before anything is sent
s = tlspin.connect_socket("127.0.0.1", port, good_fp)
t("connect_socket: correct pin returns a TLS socket", s.version() is not None); s.close()
try:
    tlspin.connect_socket("127.0.0.1", port, other_fp); t("connect_socket: wrong pin refused", False)
except ConnectionError:
    t("connect_socket: wrong pin refused", True)
sys.exit(1 if bad else 0)
