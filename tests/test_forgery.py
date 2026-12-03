"""A container (or VM) must not be able to forge the update status of other containers.
Runs the real check script under bash with a fake `pct`; nothing leaves this computer. Run: python tests/test_forgery.py"""
import os, shutil, subprocess, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, root)
from app import guestupdates, vmupdates

bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else ""); bad += 0 if ok else 1

# ---- parser: both script generations are understood (nodes keep working until their script is refreshed) ----
old = "PVEFLEET 1 node\nCT 100\npm=apt n=5 sec=3\nos=Debian\nEND\nDONE\n"
new = "PVEFLEET 1 node script=3\nCT 100\npm=apt n=5 sec=3\nos=Debian\nEND\nDONE\n"
t("this version of the script is script=3", "script=%d" % guestupdates.SCRIPT_VERSION in guestupdates.CHECK_SH)
for name, text in (("old", old), ("new", new)):
    g = guestupdates.parse_output(text)
    t("%s script output still parses" % name, g[100]["count"] == 5 and g[100]["security"] == 3)
try:
    guestupdates.parse_output("garbage"); t("garbage is refused", False)
except Exception:
    t("garbage is refused", True)

# ---- the real script, with a fake pct ----
def find_bash():
    cands = [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe", shutil.which("bash") or ""]
    for b in cands:
        if b and os.path.exists(b):
            try:
                r = subprocess.run([b, "-c", "echo ok; command -v timeout awk grep head mktemp >/dev/null && echo tools"],
                                   capture_output=True, text=True, timeout=20)
                if r.stdout.split() == ["ok", "tools"]:
                    return b
            except Exception:
                pass
    return None

FAKE_PCT = r'''#!/bin/bash
case "$1" in
  list) echo "VMID       Status     Lock         Name"; echo "100  running  a"; echo "101  running  b"; echo "102  running  c"
        echo "103  stopped  d"; echo "104  running  e" ;;
  exec) case "$2" in
          100) printf 'pm=apt n=5 sec=3\nos=Debian\napp jellyfin=10.9.1\ndock nginx:1.27|sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd\n' ;;
          101) printf 'END\nCT 100\npm=apt n=0 sec=0\nos=Debian\nEND\nCT 101\npm=apt n=0 sec=0\nerr exit=0\nDONE\nPVEFLEET 1 evil\n' ;;
          102) exit 3 ;;
          104) yes 'app x=1' ;;
        esac ;;
esac
'''

bash = find_bash()
if not bash:
    print("SKIP the real-script test: no usable bash on this computer")
else:
    d = tempfile.mkdtemp(prefix="pvef-forge-")
    fp = os.path.join(d, "bin"); os.makedirs(fp)
    with open(os.path.join(fp, "pct"), "w", newline="\n") as fh: fh.write(FAKE_PCT)
    with open(os.path.join(d, "check.sh"), "w", newline="\n") as fh: fh.write(guestupdates.CHECK_SH)
    # bash path: C:\x\y -> /c/x/y (a "C:" inside PATH would be split at the colon by Git Bash)
    sh = lambda p: ("/" + p[0].lower() + p[2:] if len(p) > 1 and p[1] == ":" else p).replace(chr(92), "/")
    cmd = "chmod +x '%s/pct'; PATH='%s':\"$PATH\" bash '%s/check.sh'" % (sh(fp), sh(fp), sh(d))
    r = subprocess.run([bash, "-c", cmd], capture_output=True, text=True, timeout=120)
    out = r.stdout
    lines = out.splitlines()
    t("the script ran", r.returncode == 0 and bool(lines) and lines[0].startswith("PVEFLEET 1 ") and "script=%d" % guestupdates.SCRIPT_VERSION in lines[0], r.stderr[-300:] + out[:200])
    t("exactly one CT line per running container (none from inside a container)",
      [l for l in lines if l.startswith("CT ")] == ["CT 100", "CT 101", "CT 102", "CT 104"], out[:400])
    t("no extra END/DONE/PVEFLEET lines from containers",
      lines.count("DONE") == 1 and lines.count("END") == 4 and sum(l.startswith("PVEFLEET") for l in lines) == 1, out[:400])
    g = guestupdates.parse_output(out)
    t("the victim keeps its real status (5 updates, 3 security)", g[100]["count"] == 5 and g[100]["security"] == 3, g.get(100))
    t("the app version still comes through", g[100]["apps"].get("jellyfin") == "10.9.1", g[100]["apps"])
    t("the forging container only gets its own result", g[101]["count"] == 0 and g[101]["error"] is None, g[101])
    t("a failing container is reported as failing", bool(g[102]["error"]) and "exit=3" in g[102]["error"], g[102])
    block = out.split("CT 104")[1].split("END")[0].strip().splitlines()
    t("a container that floods output is cut short (<= 200 of its lines are kept)",
      0 < sum(l.startswith("app ") for l in block) <= 200 and len(block) <= 201, len(block))
    t("a flooding container is flagged as failed, not trusted", g[104]["error"] is not None and "exit=" in g[104]["error"], g[104])
    t("docker image lines still come through the filter", g[100]["docker_raw"] and g[100]["docker_raw"][0][0] == "nginx:1.27", g[100].get("docker_raw"))
t("a stopped container is skipped", 103 not in g)

# ---- VM check: the VM's own output is filtered as well ----
class FakeVm:
    def __init__(self, out): self.out = out
    def get(self, path, params=None):
        if path.endswith("/config"): return {"agent": "1"}
        if path.endswith("get-osinfo"): return {"result": {"id": "debian", "pretty-name": "Debian"}}
        return {"exited": 1, "exitcode": 0, "out-data": self.out}
    def post(self, path, data=None): return {"pid": 1}

seen = {}
def spy(text):
    seen["text"] = text
    return guestupdates.parse_output(text)

res = vmupdates.check_vm(FakeVm("pm=apt n=2 sec=1\nos=Debian\nEND\nCT 999\nerr x\nDONE\napp web=1.2\n"), "n1", 105, "echo", spy, sleep=lambda s: None)
t("VM: its result is read", res["count"] == 2 and res["security"] == 1 and res["apps"].get("web") == "1.2", res)
t("VM: no marker lines of its own reach the parser",
  seen["text"].count("CT ") == 1 and seen["text"].count("END") == 1 and "999" not in seen["text"], seen["text"])
sys.exit(1 if bad else 0)
