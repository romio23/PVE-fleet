"""First-run setup is protected by a one-time code (except from a browser on this computer).
Run: python tests/test_setup.py"""
import os, re, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
os.environ["DEMO"] = "1"
bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else ""); bad += 0 if ok else 1

from app import create_app, auth
FORM = {"username": "admin", "password": "demo-pass-123", "password2": "demo-pass-123", "pin": "1234", "pin2": "1234"}
REMOTE = {"base_url": "http://pve.example.com"}

def fresh():
    os.environ["PVEF_DATA"] = tempfile.mkdtemp(prefix="pvef-setup-")
    auth.setup_limiter.state.clear()
    app = create_app(start_collector=False)
    return app, app.extensions["settings"], os.path.join(os.environ["PVEF_DATA"], "setup-code.txt")

# --- from another device ---
app, st, codefile = fresh()
code = open(codefile, encoding="utf-8").read().strip()
t("a setup code is made at start and written to data/setup-code.txt", re.match(r"^[A-Z2-9]{4}(-[A-Z2-9]{4}){2}$", code) is not None, code)
t("the code is the one in the settings store", st.ensure_setup_code() == code)
page = app.test_client().get("/setup", **REMOTE).get_data(as_text=True)
t("remote visitor sees the setup code field", 'name="setup_code"' in page)
t("the code itself is never put in the page", code not in page)
c = app.test_client()
r = c.post("/setup", data=FORM, **REMOTE)
t("remote setup without a code is refused", not st.has_admin() and "setupcode" in r.get_data(as_text=True).lower())
r = c.post("/setup", data=dict(FORM, setup_code="AAAA-BBBB-CCCC"), **REMOTE)
t("remote setup with a wrong code is refused", not st.has_admin())
r = c.post("/setup", data=dict(FORM, setup_code=code.lower().replace("-", " ")), **REMOTE)
t("remote setup with the right code works (case, dashes and spaces don't matter)", st.has_admin() and r.status_code == 302, r.status_code)
t("the code file is deleted after setup", not os.path.exists(codefile))
t("the new admin is logged in", c.get("/api/settings", **REMOTE).status_code == 200)
t("setup is closed afterwards", app.test_client().post("/setup", data=dict(FORM, username="evil", setup_code=code), **REMOTE).status_code == 302
  and st.admin_username() == "admin")

# --- brute force ---
app, st, codefile = fresh()
code = open(codefile, encoding="utf-8").read().strip()
c = app.test_client()
for i in range(5):
    c.post("/setup", data=dict(FORM, setup_code="AAAA-AAAA-A%03d" % i), **REMOTE)
r = c.post("/setup", data=dict(FORM, setup_code=code), **REMOTE)
t("after 5 wrong codes even the right one is blocked for a while", not st.has_admin() and "Te veel pogingen" in r.get_data(as_text=True))

# --- restart before setup keeps the same code ---
app, st, codefile = fresh()
code = open(codefile, encoding="utf-8").read().strip()
data_dir = os.environ["PVEF_DATA"]
app2 = create_app(start_collector=False)
t("a restart before setup keeps the same code", app2.extensions["settings"].ensure_setup_code() == code)

# --- from this computer ---
app, st, codefile = fresh()
page = app.test_client().get("/setup").get_data(as_text=True)
t("a browser on this computer is not asked for the code", 'name="setup_code"' not in page)
r = app.test_client().post("/setup", data=FORM)
t("setup from this computer works without a code", st.has_admin() and r.status_code == 302)
t("the code file is deleted here too", not os.path.exists(codefile))
app, st, codefile = fresh()
r = app.test_client().post("/setup", data=FORM, headers={"X-Forwarded-For": "203.0.113.5"})
t("behind a proxy (X-Forwarded-For) the code is required even from 127.0.0.1", not st.has_admin())
sys.exit(1 if bad else 0)
