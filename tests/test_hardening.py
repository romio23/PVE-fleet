"""config.yml (Proxmox token secrets) is private from the moment it exists, and the SSH library is a patched one.
Run: python tests/test_hardening.py"""
import os, re, stat, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
d = tempfile.mkdtemp(prefix="pvef-cfg-")
os.environ["PVEF_DATA"] = d
from app import config as config_mod

bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else ""); bad += 0 if ok else 1

# --- how the file is made (works on every OS: record what is asked of the OS) ---
opened, chmods = [], []
real_open, real_chmod = os.open, os.chmod
def spy_open(path, flags, mode=0o777, *a, **k):
    opened.append((str(path), mode)); return real_open(path, flags, mode, *a, **k)
def spy_chmod(path, mode, *a, **k):
    chmods.append((str(path), mode)); return real_chmod(path, mode, *a, **k)

path = config_mod.config_path()
os.makedirs(os.path.dirname(path), exist_ok=True)
open(path, "w").write("servers: []\n")                    # an existing, hand-made file
real_chmod(path, 0o644)
open(path + ".tmp", "w").write("leftover from an older version\n")
srv = config_mod.parse_server({"name": "pve", "host": "10.0.0.1", "token_id": "u@pve!t", "token_secret": "TOPSECRET"})
cfg = {"demo": False, "real_servers": [srv], "poll_interval": 10, "thresholds": {}}
os.open, os.chmod = spy_open, spy_chmod
try:
    config_mod.save(cfg)
finally:
    os.open, os.chmod = real_open, real_chmod

t("the new config is created with mode 0600 (not default permissions)",
  any(p.endswith("config.yml.tmp") and m == 0o600 for p, m in opened), opened)
t("the backup is made private too", any(p.endswith("config.yml.bak") and m == 0o600 for p, m in chmods), chmods)
t("the saved file holds the secret and the backup the old content",
  "TOPSECRET" in open(path).read() and open(path + ".bak").read() == "servers: []\n")
t("a leftover .tmp from an older version does not survive", not os.path.exists(path + ".tmp"))
if os.name == "posix":
    t("config.yml is 0600 on disk", stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    t("config.yml.bak is 0600 on disk", stat.S_IMODE(os.stat(path + ".bak").st_mode) == 0o600)
else:
    print("SKIP on-disk permission bits (not meaningful on this OS)")

# --- paramiko: the patched release must be allowed and installed ---
req = open(os.path.join(root, "requirements.txt")).read()
m = re.search(r"^paramiko>=(\d+)\.(\d+),<(\d+)", req, re.M)
t("requirements.txt allows paramiko 5 (fix for CVE-2026-44405) and stops at the next major",
  bool(m) and int(m.group(1)) >= 5 and int(m.group(3)) == 6, m and m.group(0))
import paramiko
t("the installed paramiko is 5 or newer", int(paramiko.__version__.split(".")[0]) >= 5, paramiko.__version__)
sys.exit(1 if bad else 0)
