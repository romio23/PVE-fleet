"""Security headers, CSP nonce, cross-site request refusal and Secure cookies behind https."""
import os, re, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
os.environ["PVEF_DATA"] = tempfile.mkdtemp(prefix="pvef-sec-")
os.environ["DEMO"] = "1"
from app import create_app
bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else ""); bad += 0 if ok else 1
app = create_app(start_collector=False)
c = app.test_client()
r = c.post("/setup", data={"username": "admin", "password": "demo-pass-123", "password2": "demo-pass-123", "pin": "1234", "pin2": "1234"})
r = c.get("/")
h = r.headers
csp = h.get("Content-Security-Policy", "")
t("page has a CSP with frame-ancestors, object-src and base-uri", all(x in csp for x in ("frame-ancestors 'self'", "object-src 'none'", "base-uri 'none'")), csp)
m = re.search(r"'nonce-([^']+)'", csp)
t("script-src has a nonce and no unsafe-inline", bool(m) and not re.search(r"script-src[^;]*'unsafe-", csp), csp)
html = r.get_data(as_text=True)
inline = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", html)
t("every inline script carries the nonce of this response", inline and all(m and ('nonce="%s"' % m.group(1)) in a for a in inline), inline)
r2 = c.get("/")
m2 = re.search(r"'nonce-([^']+)'", r2.headers.get("Content-Security-Policy", ""))
t("the nonce changes per request", m and m2 and m.group(1) != m2.group(1))
t("other headers", h.get("X-Content-Type-Options") == "nosniff" and h.get("X-Frame-Options") == "SAMEORIGIN" and "camera=()" in h.get("Permissions-Policy", ""))
t("no HSTS over plain http", "Strict-Transport-Security" not in h)
t("JSON gets the sandbox policy", c.get("/api/fleet").headers.get("Content-Security-Policy") == "default-src 'none'; sandbox")
r = c.get("/", headers={"X-Forwarded-Proto": "https"})
t("behind https: HSTS", "max-age" in r.headers.get("Strict-Transport-Security", ""))
for site in ("cross-site", "same-site"):
    r = c.post("/api/settings/password", json={}, headers={"X-PVEF": "1", "Sec-Fetch-Site": site})
    t("POST with Sec-Fetch-Site: %s is refused" % site, r.status_code == 403, r.status_code)
r = c.post("/api/settings/password", json={}, headers={"X-PVEF": "1", "Sec-Fetch-Site": "same-origin"})
t("POST same-origin passes the check", r.status_code != 403, r.status_code)
r = c.post("/api/settings/password", json={}, headers={"X-PVEF": "1"})
t("POST without Sec-Fetch-Site (curl, scripts) passes the check", r.status_code != 403, r.status_code)
c3 = app.test_client()
r = c3.post("/login", data={"username": "admin", "password": "demo-pass-123"}, headers={"X-Forwarded-Proto": "https"})
t("session cookie is Secure behind https", "Secure" in " ".join(r.headers.getlist("Set-Cookie")), r.headers.getlist("Set-Cookie"))
r = app.test_client().post("/login", data={"username": "admin", "password": "demo-pass-123"})
t("session cookie is not Secure over plain http", "Secure" not in " ".join(r.headers.getlist("Set-Cookie")))
# --- 'kiosk on this computer' must not extend to visitors behind a same-host reverse proxy ---
def kiosk_state(**kw):
    return app.test_client().get("/api/kiosk/state", **kw).status_code
t("browser on this computer (localhost, no proxy headers) is the local kiosk", kiosk_state() == 200)
for hdr in ("X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Forwarded-Host"):
    t("%s from a proxy: not local" % hdr, kiosk_state(headers={hdr: "203.0.113.5"}) == 401)
t("non-localhost Host header: not local", kiosk_state(base_url="http://pve.example.com") == 401)
t("another client address: not local", kiosk_state(environ_overrides={"REMOTE_ADDR": "192.168.1.50"}) == 401)
t("localhost with a port still counts", kiosk_state(base_url="http://localhost:8080") == 200)
t("wake-on-LAN and acknowledge need the PIN by default",
  {"node_wol", "ack"} <= set(app.extensions["settings"].kiosk["pin_actions"]))

# --- the console only types the upgrade command by itself when opened from this dashboard ---
srv = next(iter(app.extensions["collector"].clients))
url = "/console/%s/pve-01?type=lxc&vmid=101&cmd=apk" % srv
def auto(**kw):
    html = c.get(url, **kw).get_data(as_text=True)
    m = re.search(r'id="upgrade"[^>]*data-auto="(\d)"', html)
    return m.group(1) if m else None
t("console opened from the dashboard (same-origin): auto-run", auto(headers={"Sec-Fetch-Site": "same-origin"}) == "1")
for site in ("cross-site", "same-site", "none"):
    t("console opened via %s navigation: no auto-run" % site, auto(headers={"Sec-Fetch-Site": site}) == "0")
t("old browser, no Referer: no auto-run", auto() == "0")
t("old browser, Referer from another site: no auto-run", auto(headers={"Referer": "https://evil.example/x"}) == "0")
t("old browser, Referer from this site: auto-run", auto(headers={"Referer": "http://localhost/updates"}) == "1")
# --- logout: a link on another site must not log the admin out (or end the Proxmox root sessions) ---
cl = app.test_client()
cl.post("/login", data={"username": "admin", "password": "demo-pass-123"})
t("logged in before the logout tests", cl.get("/api/settings").status_code == 200)
r = cl.get("/logout")
t("GET /logout does not log out (redirects home)", r.status_code == 302 and r.headers["Location"].endswith("/") and cl.get("/api/settings").status_code == 200)
r = cl.post("/logout", headers={"Sec-Fetch-Site": "cross-site"})
t("cross-site POST /logout refused (Sec-Fetch-Site)", r.status_code == 403 and cl.get("/api/settings").status_code == 200)
r = cl.post("/logout", headers={"Origin": "https://evil.example"})
t("cross-site POST /logout refused (Origin, old browsers)", r.status_code == 403 and cl.get("/api/settings").status_code == 200)
r = cl.post("/logout", headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
t("same-origin POST /logout logs out", r.status_code == 302 and "/login" in r.headers["Location"] and cl.get("/api/settings").status_code == 401)
# --- sessions are server-side: a copied cookie dies at logout, expiry and password change ---
import time as _time
st = app.extensions["settings"]
def login_client(remember=False):
    k = app.test_client()
    k.post("/login", data={"username": "admin", "password": "demo-pass-123", **({"remember": "1"} if remember else {})})
    return k
def alive(k):
    return k.get("/api/settings").status_code == 200
def clone(k):
    n = app.test_client()
    for ck in k._cookies.values():
        n.set_cookie(ck.key, ck.value)
    return n
victim = login_client()
thief = clone(victim)                      # a copied session cookie
t("a copied session cookie works while the session is valid", alive(thief))
victim.post("/logout", headers={"Sec-Fetch-Site": "same-origin"})
t("after logout the copied cookie is dead (server-side revocation)", not alive(thief))
a, b = login_client(), login_client(True)
t("two sessions exist side by side", alive(a) and alive(b))
for s in st._sessions().values():          # age every session: not remembered 13 h idle, remembered 8 days idle
    s["seen"] -= (13 * 3600) if not s["remember"] else (8 * 86400)
t("without 'remember me': idle for 13 h -> expired", not alive(a))
t("with 'remember me': idle for 8 days -> expired", not alive(b))
d = login_client(True)
for s in st._sessions().values():
    s["created"] -= 31 * 86400; s["seen"] = int(_time.time())
t("never longer than 30 days, even when in use", not alive(d))
e = login_client(True)
for s in st._sessions().values():
    s["seen"] -= 3 * 86400
t("remembered session idle 3 days is still valid", alive(e))
t("expired sessions are pruned from the store", len([1 for s in st._sessions().values() if not st._session_live(s, int(_time.time()))]) <= 1)
f, g2 = login_client(), login_client()
r = f.post("/api/settings/password", json={"current": "demo-pass-123", "new": "demo-pass-456", "new2": "demo-pass-456"}, headers={"X-PVEF": "1"})
t("password change succeeds", r.status_code == 200, r.get_data(as_text=True))
t("password change keeps this session", alive(f))
t("password change ends the other sessions", not alive(g2))
from app.settings import SettingsStore
sid = st.new_session(remember=True)
t("sessions survive a restart", SettingsStore(app.config["PVEF_DATA"]).check_session(sid))
t("only a hash of the session id is stored", sid not in open(st.path, encoding="utf-8").read() and all(len(k) == 64 for k in st._sessions()))
t("an unknown or empty session id is refused", not st.check_session("nope") and not st.check_session(None))
t("the menu logs out with a POST form, not a link", 'action="/logout"' in f.get("/").get_data(as_text=True) and 'href="/logout"' not in f.get("/").get_data(as_text=True))
sys.exit(1 if bad else 0)
