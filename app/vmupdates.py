"""Updates in VM's (Debian, Ubuntu en andere Linux) controleren via de QEMU guest agent van Proxmox.

Alleen lezen: in de VM draait hetzelfde controlescript als in een container. Dat kijkt welke pakketten er
bijgewerkt kunnen worden (`apt-get -s dist-upgrade`, een simulatie) en installeert niets. Het ververst hooguit
de pakketlijsten, zoals in containers. Bijwerken doet de gebruiker zelf (SSH of de console van Proxmox).

Per VM:  config (staat de agent aan?)  ->  get-osinfo (draait de agent, is het Linux?)  ->  agent/exec
         ->  exec-status net zo lang vragen tot het script klaar is.
Rechten van het token: VM.GuestAgent.Unrestricted (Proxmox 9) of VM.Monitor (Proxmox 8 en ouder).
"""
import logging
import re
import time

from .pve import PveError, PvePermissionError

log = logging.getLogger(__name__)

EXEC_TIMEOUT = 240      # seconden dat het script in de VM mag duren
POLL = 1.5


def inner_script(check_sh):
    """Het deel van het controlescript dat in één gast draait (staat tussen INNER=$(cat <<'EOS' en EOS)."""
    m = re.search(r"INNER=\$\(cat <<'EOS'\n(.*?)\nEOS\n\)", check_sh, re.S)
    if not m:
        raise RuntimeError("controlescript heeft geen INNER-deel")
    return m.group(1)


def agent_enabled(cfg):
    """De optie 'agent' in de VM-config: '1', '0' of 'enabled=1,fstrim_cloned_disks=1'."""
    v = str((cfg or {}).get("agent") or "").strip()
    if not v:
        return False
    first = v.split(",")[0].strip()
    if first.startswith("enabled="):
        first = first[8:]
    return first.lower() in ("1", "true", "yes", "on")


def _friendly(err):
    s = str(err)
    low = s.lower()
    if "not running" in low and "agent" in low:
        return "guest agent reageert niet: draait qemu-guest-agent in de VM?"
    if "timeout" in low or "time-out" in low or "timed out" in low:
        return "guest agent time-out: de VM antwoordt niet op tijd"
    if "is not running" in low:
        return "de VM draait niet"
    if "not allowed" in low or "permission" in low:
        return "geen rechten voor de guest agent"
    return s[:160]


# Windows (experimenteel): alleen tellen wat Windows Update als beschikbaar ziet, niets downloaden of installeren.
WIN_PS = (
    "$ErrorActionPreference='Stop';"
    "try{$r=(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher().Search(\"IsInstalled=0 and IsHidden=0 and Type='Software'\");"
    "$n=$r.Updates.Count;$s=0;foreach($u in $r.Updates){if($u.MsrcSeverity -eq 'Critical' -or $u.MsrcSeverity -eq 'Important'){$s++}};"
    "Write-Output \"pm=winupdate n=$n sec=$s\"}catch{Write-Output 'pm=none n=-1 sec=0'};"
    "Write-Output ('os='+(Get-CimInstance Win32_OperatingSystem).Caption)"
)
WIN_CMD = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", WIN_PS]
WIN_TIMEOUT = 420       # Windows Update zoeken kan een paar minuten duren


def check_vm(c, node, vmid, inner, parse, timeout=EXEC_TIMEOUT, sleep=time.sleep, windows=False):
    """Uitslag van één VM in dezelfde vorm als een container. Geeft None als de VM geen Linux met agent is
    die we moeten tonen. Gooit PvePermissionError als het token de agent niet mag gebruiken."""
    base = "/nodes/{}/qemu/{}".format(node, vmid)
    try:
        cfg = c.get(base + "/config") or {}
    except PvePermissionError:
        cfg = None       # VM.Audit ontbreekt: gewoon proberen
    except PveError:
        cfg = None
    if cfg is not None and not agent_enabled(cfg):
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": None,
                "error": "guest agent staat uit (VM, Opties, QEMU Guest Agent)", "noagent": True}
    try:
        info = c.get(base + "/agent/get-osinfo") or {}
    except PvePermissionError:
        raise
    except PveError as e:
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": None,
                "error": _friendly(e), "noagent": True}
    info = info.get("result", info) if isinstance(info, dict) else {}
    osid = str(info.get("id") or "").lower()
    pretty = str(info.get("pretty-name") or info.get("name") or "")[:80] or None
    is_win = osid.startswith("mswindows")
    if osid and ((is_win and not windows) or osid in ("freebsd", "openbsd", "netbsd", "macos", "darwin")):
        # geen pakketbeheer dat we kennen (of Windows staat niet aan): tonen zonder aantal
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": pretty, "error": None}
    if is_win:
        timeout = max(timeout, WIN_TIMEOUT)
    try:
        started = c.post(base + "/agent/exec", {"command": WIN_CMD if is_win else ["/bin/sh", "-c", inner]}) or {}
        pid = started.get("pid")
        if pid is None:
            raise PveError("guest agent gaf geen proces terug")
        t0 = time.time()
        st = {}
        while True:
            st = c.get(base + "/agent/exec-status", {"pid": pid}) or {}
            if st.get("exited"):
                break
            if time.time() - t0 > timeout:
                return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": pretty,
                        "error": "controle duurde langer dan {} seconden".format(timeout)}
            sleep(POLL)
    except PvePermissionError:
        raise
    except PveError as e:
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": pretty, "error": _friendly(e)}
    # The VM controls this text: keep only the line types the script prints (no CT/END/err lines of its own).
    lines = [ln for ln in str(st.get("out-data") or "").splitlines() if ln.startswith(("pm=", "os=", "app ", "dock "))][:200]
    out = "\n".join(lines)
    if "pm=" not in out:
        code = st.get("exitcode")
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": pretty,
                "error": "script gaf geen uitslag (exitcode {})".format(code if code is not None else "?")}
    text = "PVEFLEET 1 vm\nCT {}\n{}\nEND\n".format(vmid, out.strip())
    gres = parse(text).get(vmid)
    if not gres:
        return {"vmid": vmid, "apps": {}, "pm": None, "count": None, "security": None, "os": pretty, "error": "onleesbare uitslag"}
    if not gres.get("os"):
        gres["os"] = pretty
    return gres
