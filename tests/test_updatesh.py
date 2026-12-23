"""1.5.9: update.sh refuses to install an older version unless --force is given."""
import os, shutil, subprocess, sys, tempfile
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
bad = 0
def t(n, ok, extra=""):
    global bad
    print(("OK  " if ok else "FOUT"), n, extra if not ok else "", flush=True); bad += 0 if ok else 1

def tree(parent, version, marker):
    os.makedirs(os.path.join(parent, "app"), exist_ok=True)
    open(os.path.join(parent, "run.py"), "w").write("# run\n")
    open(os.path.join(parent, "app", "__init__.py"), "w").write('__version__ = "%s"\n' % version)
    open(os.path.join(parent, "marker.txt"), "w").write(marker)

def case(installed, offered, *flags):
    d = tempfile.mkdtemp(); inst = os.path.join(d, "pve-fleet"); new = os.path.join(d, "new")
    tree(inst, installed, "installed"); shutil.copy(os.path.join(root, "update.sh"), os.path.join(inst, "update.sh"))
    tree(new, offered, "offered")
    fake = os.path.join(d, "bin"); os.makedirs(fake)          # a docker that does not work: the script stops after copying the files
    open(os.path.join(fake, "docker"), "w").write("#!/bin/sh\nexit 1\n"); os.chmod(os.path.join(fake, "docker"), 0o755)
    env = dict(os.environ, PATH=fake + os.pathsep + os.environ["PATH"])
    r = subprocess.run(["sh", "update.sh"] + list(flags) + [new], cwd=inst, capture_output=True, text=True, env=env, timeout=60)
    return r, open(os.path.join(inst, "marker.txt")).read()

r, m = case("1.5.7", "1.5.6")
t("older version: refused, nothing changed", r.returncode == 1 and m == "installed" and "NEWER" in r.stdout and "--force" in r.stdout, r.stdout + r.stderr)
r, m = case("1.5.7", "1.5.6", "--force")
t("older version with --force: installed, and it says so", r.returncode == 0 and m == "offered" and "Downgrading from 1.5.7 to 1.5.6" in r.stdout, r.stdout + r.stderr)
r, m = case("1.5.7", "1.5.8")
t("newer version: installed", r.returncode == 0 and m == "offered", r.stdout + r.stderr)
r, m = case("1.5.7", "1.5.7")
t("same version: still allowed (repair)", r.returncode == 0 and m == "offered" and "same version" in r.stdout, r.stdout + r.stderr)
r, m = case("1.5.9", "1.5.10")
t("1.5.10 is newer than 1.5.9 (numeric, not text)", r.returncode == 0 and m == "offered", r.stdout + r.stderr)
r, m = case("1.5.10", "1.5.9")
t("1.5.9 is older than 1.5.10", r.returncode == 1 and m == "installed", r.stdout + r.stderr)
r, m = case("1.6.0", "1.5.9")
t("a lower minor version is a downgrade", r.returncode == 1 and m == "installed")
# a zip given relative to the folder you are in, and a zip that does not exist
d = tempfile.mkdtemp(); inst = os.path.join(d, "pve-fleet"); tree(inst, "1.5.9", "installed"); shutil.copy(os.path.join(root, "update.sh"), inst)
tree(os.path.join(d, "src"), "1.5.10", "offered"); shutil.make_archive(os.path.join(d, "new"), "zip", os.path.join(d, "src"))
fake = os.path.join(d, "bin"); os.makedirs(fake); open(os.path.join(fake, "docker"), "w").write("#!/bin/sh\nexit 1\n"); os.chmod(os.path.join(fake, "docker"), 0o755)
env = dict(os.environ, PATH=fake + os.pathsep + os.environ["PATH"])
r = subprocess.run(["sh", os.path.join(inst, "update.sh"), "nope.zip"], cwd=d, capture_output=True, text=True, env=env, timeout=60)
t("missing zip: clear message, no traceback", r.returncode == 1 and "File not found" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)
r = subprocess.run(["sh", os.path.join(inst, "update.sh"), "new.zip"], cwd=d, capture_output=True, text=True, env=env, timeout=60)
t("zip relative to the current folder is found", r.returncode == 0 and open(os.path.join(inst, "marker.txt")).read() == "offered", r.stdout + r.stderr)
print("klaar, %d fouten" % bad)
sys.exit(1 if bad else 0)
