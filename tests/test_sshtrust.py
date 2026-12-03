"""SSH host keys are never trusted automatically: unknown -> refused + pending; only an explicit,
fingerprint-matching confirmation by the administrator trusts the key.
Uses a tiny local SSH server (paramiko); nothing leaves this computer. Run: python tests/test_sshtrust.py"""
import os, socket, sys, tempfile, threading, time
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
data = tempfile.mkdtemp(prefix="pvef-ssh-")
os.environ["PVEF_DATA"] = data
os.environ["DEMO"] = "1"
import paramiko
from app import create_app, appdeploy, guestupdates, sshtrust
from app.pve import PveError

bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else ""); bad += 0 if ok else 1

# ---- a minimal SSH server that accepts any public key ----
class Srv(paramiko.ServerInterface):
    def check_auth_publickey(self, u, k): return paramiko.AUTH_SUCCESSFUL
    def get_allowed_auths(self, u): return "publickey"
    def check_channel_request(self, k, c): return paramiko.OPEN_SUCCEEDED
def start_server(hostkey, port=0):
    ls = socket.socket(); ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    for _ in range(50):          # the old listener may need a moment to let go of the port
        try:
            ls.bind(("127.0.0.1", port)); break
        except OSError:
            time.sleep(0.2)
    else:
        ls.bind(("127.0.0.1", port))
    ls.listen(8)
    keep = []
    def serve():
        while True:
            try: conn, _ = ls.accept()
            except OSError: return
            tr = paramiko.Transport(conn); tr.add_server_key(hostkey); keep.append(tr)
            try: tr.start_server(server=Srv())
            except Exception: pass
    threading.Thread(target=serve, daemon=True).start()
    return ls, keep
hostkey = paramiko.ECDSAKey.generate(bits=256)
ls, keep = start_server(hostkey)
port = ls.getsockname()[1]
name = "[127.0.0.1]:%d" % port
kh = os.path.join(data, "ssh", "known_hosts")

app = create_app(start_collector=False)
store = app.extensions["appdeploy"]

# ---- 1. unknown key: refused, nothing written, key kept as pending ----
try:
    appdeploy._connect(store, "127.0.0.1", port, "root"); t("unknown host key is refused (apps / console / rolling updates)", False)
except sshtrust.HostKeyUnknown as e:
    t("unknown host key is refused (apps / console / rolling updates)", True)
    t("the message names the host and its fingerprint", name in str(e) and sshtrust.fingerprint(hostkey) in str(e), str(e))
t("nothing is written to known_hosts without confirmation", not os.path.exists(kh) or name not in open(kh).read())
pend = sshtrust.pending()
t("the key is kept as pending with its real fingerprint", len(pend) == 1 and pend[0]["host"] == name and pend[0]["fp"] == sshtrust.fingerprint(hostkey), pend)
gstore = app.extensions["guestupdates"] if "guestupdates" in app.extensions else guestupdates.Store(data)
try:
    guestupdates._ssh_run(gstore, "127.0.0.1", port, "root"); t("the container-update check refuses it too", False)
except sshtrust.HostKeyUnknown:
    t("the container-update check refuses it too", True)

# ---- 2. the API: admin only, header required, fingerprint must match ----
anon = app.test_client()
anon.post("/setup", data={"username": "admin", "password": "demo-pass-123", "password2": "demo-pass-123", "pin": "1234", "pin2": "1234"})
other = app.test_client()
t("not logged in: pending list refused", other.get("/api/ssh/pending", base_url="http://pve.example.com").status_code == 401)
t("not logged in: trust refused", other.post("/api/ssh/trust", json={"host": name, "fingerprint": pend[0]["fp"]}, headers={"X-PVEF": "1"}, base_url="http://pve.example.com").status_code == 401)
adm = app.test_client()
adm.post("/login", data={"username": "admin", "password": "demo-pass-123"})
r = adm.get("/api/ssh/pending")
t("admin sees the pending key", r.status_code == 200 and r.get_json()["pending"][0]["fp"] == pend[0]["fp"])
t("trust without the X-PVEF header is refused", adm.post("/api/ssh/trust", json={"host": name, "fingerprint": pend[0]["fp"]}).status_code == 400)
r = adm.post("/api/ssh/trust", json={"host": name, "fingerprint": "SHA256:wrong"}, headers={"X-PVEF": "1"})
t("a wrong fingerprint does not trust it", r.status_code == 409 and not (os.path.exists(kh) and name in open(kh).read()))
r = adm.post("/api/ssh/trust", json={"host": "[10.9.9.9]:22", "fingerprint": pend[0]["fp"]}, headers={"X-PVEF": "1"})
t("a host that is not pending cannot be trusted", r.status_code == 409)

# ---- 3. after explicit trust the connection works ----
r = adm.post("/api/ssh/trust", json={"host": name, "fingerprint": pend[0]["fp"]}, headers={"X-PVEF": "1"})
t("the right fingerprint trusts the key", r.status_code == 200 and name in open(kh).read(), r.get_data(as_text=True))
t("pending is cleared", sshtrust.pending() == [])
try:
    cl = appdeploy._connect(store, "127.0.0.1", port, "root"); t("after trusting, the connection works", cl.get_transport().is_authenticated()); cl.close()
except Exception as e:
    t("after trusting, the connection works", False, repr(e))

# ---- 4. a different key for a trusted host is still refused ----
try: ls.shutdown(socket.SHUT_RDWR)
except OSError: pass
ls.close(); [x.close() for x in keep]
evil = paramiko.ECDSAKey.generate(bits=256)
ls4, keep4 = start_server(evil, port)
try:
    appdeploy._connect(store, "127.0.0.1", port, "root"); t("a changed host key is refused", False)
except sshtrust.HostKeyUnknown:
    t("a changed host key is refused", False, "treated as unknown, not as changed")
except PveError as e:
    t("a changed host key is refused", "veranderd" in str(e), str(e))
t("a changed key is not offered for trusting", sshtrust.pending() == [])

# ---- 5. dismiss + pending expiry ----
class K:  # stand-in key for the pending list
    def asbytes(self): return b"x"
    def get_name(self): return "ssh-test"
sshtrust.PENDING["h1"] = {"key": K(), "fp": "SHA256:a", "seen": 0}
t("old pending keys expire", sshtrust.pending() == [])
sshtrust.PENDING["h2"] = {"key": K(), "fp": "SHA256:b", "seen": 10 ** 12}
t("dismiss removes a pending key", sshtrust.dismiss("h2") and sshtrust.pending() == [])
t("the page loads the trust banner for the admin", 'id="ssh-trust"' in adm.get("/").get_data(as_text=True))
sys.exit(1 if bad else 0)
