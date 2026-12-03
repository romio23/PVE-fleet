"""Instellingen die je in het dashboard aanpast (data/settings.json).

Bevat het beheerdersaccount, de kiosk-pincode en gekoppelde schermen. Wachtwoorden,
pincodes en kiosk-tokens worden alleen als hash opgeslagen.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from werkzeug.security import check_password_hash, generate_password_hash

HASH = "pbkdf2:sha256:260000"

# Acties waarvoor de kiosk om de pincode kan vragen
PIN_ACTION_KEYS = ["node_reboot", "node_shutdown", "node_wol", "ack"]
DEFAULT_KIOSK = {
    "pin_enabled": True,
    "pin_hash": None,
    "pin_changed": None,
    "pin_len": 4,
    "unlock_seconds": 120,        # 0 = bij elke actie opnieuw vragen
    "lockout_seconds": 60,        # na 5 foute pogingen; -1 = tot vrijgave in Instellingen
    "pin_actions": ["node_reboot", "node_shutdown", "node_wol", "ack"],
    "readonly": False,            # kiosk zonder actieknoppen
    "allow_ack": True,            # meldingen bevestigen vanaf de kiosk
    "localhost_auto": True,       # browser op deze computer zelf mag zonder koppelen de kiosk tonen
}


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# Blokken van het overzicht. Elk blok hoort bij een vaste zone; je kiest wat zichtbaar is en de volgorde binnen een zone.
OVERVIEW_ZONES = (("top", ("kpis",)), ("main", ("trend", "clusters", "alone")), ("side", ("alerts", "backups", "tasks")))
OVERVIEW_BLOCKS = tuple(b for _z, bs in OVERVIEW_ZONES for b in bs)


class SettingsStore:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "settings.json")
        self.lock = threading.RLock()
        self.data = {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        changed = False
        if not self.data.get("secret_key"):
            self.data["secret_key"] = secrets.token_hex(32)
            changed = True
        kiosk = dict(DEFAULT_KIOSK)
        kiosk.update(self.data.get("kiosk") or {})
        self.data["kiosk"] = kiosk
        self.data.setdefault("devices", [])
        self.data.setdefault("admin", None)
        if changed:
            self.save()

    def save(self):
        with self.lock:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    # ---------- indeling van het overzicht ----------
    def overview_layout(self):
        """{"order": [alle blokken, per zone in de gekozen volgorde], "hidden": [verborgen blokken]}."""
        saved = (self.data.get("layout") or {}).get("overview") or {}
        return normalize_layout(saved.get("order"), saved.get("hidden"))

    def set_overview_layout(self, order, hidden):
        lay = normalize_layout(order, hidden)
        with self.lock:
            self.data.setdefault("layout", {})["overview"] = lay
            self.save()
        return lay

    # ---------- beheerder ----------
    @property
    def secret_key(self):
        return self.data["secret_key"]

    def has_admin(self):
        return bool(self.data.get("admin"))

    def admin_username(self):
        return (self.data.get("admin") or {}).get("username")

    def set_admin(self, username, password):
        with self.lock:
            self.data["admin"] = {"username": username, "password_hash": generate_password_hash(password, method=HASH),
                                  "changed": int(time.time())}
            self.save()

    def check_admin(self, username, password):
        a = self.data.get("admin")
        if not a:
            return False
        ok_user = hmac.compare_digest(username.strip().lower(), a["username"].lower())
        return check_password_hash(a["password_hash"], password) and ok_user

    # ---------- setupcode (eerste start) ----------
    # Until an administrator exists, /setup is open. Without a code, whoever reaches the port first would
    # become admin. So setup needs this one-time code (shown in the console / log and in data/setup-code.txt),
    # except from a browser on this computer itself.
    _CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no 0/O/1/I

    @property
    def setup_code_path(self):
        return os.path.join(os.path.dirname(self.path) or ".", "setup-code.txt")

    def ensure_setup_code(self):
        """The current code; made (and written to data/setup-code.txt) when there is none. None once an admin exists."""
        if self.has_admin():
            return None
        with self.lock:
            code = getattr(self, "_setup_code", None)
            if not code:
                try:
                    with open(self.setup_code_path, encoding="utf-8") as fh:
                        code = fh.read().strip() or None     # the same code after a restart
                except OSError:
                    code = None
            if not code:
                raw = "".join(secrets.choice(self._CODE_CHARS) for _ in range(12))
                code = "-".join(raw[i:i + 4] for i in (0, 4, 8))
                fd = os.open(self.setup_code_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(code + "\n")
            self._setup_code = code
            return code

    def check_setup_code(self, given):
        code = self.ensure_setup_code()
        norm = lambda s: "".join(str(s or "").upper().split()).replace("-", "")
        return bool(code) and hmac.compare_digest(norm(given), norm(code))

    def clear_setup_code(self):
        self._setup_code = None
        try:
            os.remove(self.setup_code_path)
        except OSError:
            pass

    # ---------- inlogsessies (server-side, in te trekken) ----------
    # The cookie only carries a random session id; the server decides whether it is still valid. So logging
    # out, a restart-proof expiry and a stolen cookie all behave: a revoked or expired id is dead at once.
    SESSION_MAX = 30 * 86400            # absolute: never longer than this
    SESSION_IDLE = 7 * 86400            # 'remember me': unused for this long -> gone
    SESSION_IDLE_SHORT = 12 * 3600      # without 'remember me' (browser-session cookie)

    def _sessions(self):
        return self.data.setdefault("sessions", {})

    def _session_live(self, s, now):
        idle = self.SESSION_IDLE if s.get("remember") else self.SESSION_IDLE_SHORT
        return now - s.get("created", 0) < self.SESSION_MAX and now - s.get("seen", 0) < idle

    def new_session(self, remember=False):
        sid = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.lock:
            sess = self._sessions()
            for k in [k for k, v in sess.items() if not self._session_live(v, now)]:
                del sess[k]
            sess[_sha(sid)] = {"created": now, "seen": now, "remember": bool(remember)}
            self.save()
        return sid

    def check_session(self, sid):
        if not sid:
            return False
        key, now = _sha(str(sid)), int(time.time())
        s = self._sessions().get(key)
        if not s:
            return False
        if not self._session_live(s, now):
            with self.lock:
                self._sessions().pop(key, None)
                self.save()
            return False
        if now - s["seen"] > 300:       # sliding idle window; not written on every request
            with self.lock:
                s["seen"] = now
                self.save()
        return True

    def end_session(self, sid):
        if not sid:
            return
        with self.lock:
            if self._sessions().pop(_sha(str(sid)), None) is not None:
                self.save()

    def end_all_sessions(self):
        with self.lock:
            self.data["sessions"] = {}
            self.save()

    def admin_stamp(self):
        """Verandert na een wachtwoordwijziging; oude sessies worden dan ongeldig."""
        a = self.data.get("admin") or {}
        return _sha(a.get("password_hash", ""))[:12]

    # ---------- kiosk / pincode ----------
    @property
    def kiosk(self):
        return self.data["kiosk"]

    def set_pin(self, pin):
        with self.lock:
            self.kiosk["pin_hash"] = generate_password_hash(pin, method=HASH)
            self.kiosk["pin_changed"] = int(time.time())
            self.kiosk["pin_len"] = len(pin)
            self.save()

    def check_pin(self, pin):
        h = self.kiosk.get("pin_hash")
        return bool(h) and check_password_hash(h, pin)

    def update_kiosk(self, values):
        k = self.kiosk
        with self.lock:
            for key in ("pin_enabled", "readonly", "allow_ack", "localhost_auto"):
                if key in values:
                    k[key] = bool(values[key])
            if "unlock_seconds" in values:
                v = int(values["unlock_seconds"])
                if v not in (0, 30, 120, 300):
                    raise ValueError("ongeldige ontgrendeltijd")
                k["unlock_seconds"] = v
            if "lockout_seconds" in values:
                v = int(values["lockout_seconds"])
                if v not in (60, 300, -1):
                    raise ValueError("ongeldige blokkeertijd")
                k["lockout_seconds"] = v
            if "pin_actions" in values:
                acts = [a for a in values["pin_actions"] if a in PIN_ACTION_KEYS]
                k["pin_actions"] = acts
            self.save()

    def public_kiosk(self):
        k = dict(self.kiosk)
        k["pin_set"] = bool(k.pop("pin_hash", None))
        return k

    # ---------- gekoppelde schermen ----------
    def add_device(self, name, ip=None):
        dev_id = secrets.token_hex(4)
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.data["devices"].append({"id": dev_id, "name": name[:40] or "Scherm", "token_hash": _sha(token),
                                         "created": int(time.time()), "last_seen": int(time.time()), "last_ip": ip})
            self.save()
        return dev_id, "{}.{}".format(dev_id, token)

    def device_from_cookie(self, value):
        if not value or "." not in value:
            return None
        dev_id, token = value.split(".", 1)
        for d in self.data["devices"]:
            if d["id"] == dev_id and hmac.compare_digest(d["token_hash"], _sha(token)):
                return d
        return None

    def touch_device(self, dev, ip):
        now = int(time.time())
        if now - (dev.get("last_seen") or 0) > 120 or dev.get("last_ip") != ip:
            with self.lock:
                dev["last_seen"], dev["last_ip"] = now, ip
                self.save()

    def rename_device(self, dev_id, name):
        with self.lock:
            for d in self.data["devices"]:
                if d["id"] == dev_id:
                    d["name"] = name[:40] or d["name"]
                    self.save()
                    return True
        return False

    def remove_device(self, dev_id):
        with self.lock:
            before = len(self.data["devices"])
            self.data["devices"] = [d for d in self.data["devices"] if d["id"] != dev_id]
            self.save()
            return len(self.data["devices"]) < before

    def public_devices(self):
        return [{k: d.get(k) for k in ("id", "name", "created", "last_seen", "last_ip")} for d in self.data["devices"]]


class Limiter:
    """Telt mislukte pogingen per sleutel (IP-adres of scherm) en blokkeert tijdelijk."""

    def __init__(self, max_fails=5):
        self.max_fails = max_fails
        self.state = {}
        self.lock = threading.Lock()

    def locked_for(self, key):
        st = self.state.get(key)
        if not st or not st.get("until"):
            return 0
        left = st["until"] - time.time()
        if left <= 0:
            self.state.pop(key, None)
            return 0
        return left

    def fail(self, key, lock_seconds):
        """Registreer een mislukte poging; geeft (resterende pogingen, blokkeerduur) terug."""
        with self.lock:
            st = self.state.setdefault(key, {"fails": 0, "until": 0})
            st["fails"] += 1
            if st["fails"] >= self.max_fails:
                st["fails"] = 0
                st["until"] = float("inf") if lock_seconds < 0 else time.time() + lock_seconds
                return 0, lock_seconds
            return self.max_fails - st["fails"], 0

    def reset(self, key):
        self.state.pop(key, None)

    def clear(self):
        n = sum(1 for k in list(self.state) if self.locked_for(k))
        self.state.clear()
        return n

    def locked_keys(self):
        return [k for k in list(self.state) if self.locked_for(k)]


def normalize_layout(order, hidden):
    """Maak van wat de browser stuurt een geldige indeling: onbekende blokken vallen weg, ontbrekende komen op hun
    standaardplek terug, en een blok blijft altijd in zijn eigen zone."""
    order = [b for b in (order if isinstance(order, list) else []) if isinstance(b, str)]
    hidden = [b for b in (hidden if isinstance(hidden, list) else []) if isinstance(b, str) and b in OVERVIEW_BLOCKS]
    out = []
    for _zone, blocks in OVERVIEW_ZONES:
        mine = [b for b in order if b in blocks]
        seen = []
        for b in mine + list(blocks):
            if b not in seen:
                seen.append(b)
        out.extend(seen)
    return {"order": out, "hidden": [b for b in OVERVIEW_BLOCKS if b in hidden]}
