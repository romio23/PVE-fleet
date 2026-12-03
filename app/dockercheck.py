"""Docker-images in VM's en containers: staat er een nieuwere versie van de tag klaar? (alleen kijken)

In de gast vraagt het controlescript `docker ps` en de digests van de lokale images (RepoDigests). Hier vragen we aan het
register welke digest de tag nu heeft (een HEAD-verzoek op de manifest, geen pull, telt niet mee voor de limiet van Docker Hub)
en vergelijken we die. Gelijk = bijgewerkt; anders staat er een nieuwere image klaar.
Alleen bekende openbare registers (zie REGISTRIES); eigen of private registers worden overgeslagen. Bijwerken doe je zelf:
`docker compose pull && docker compose up -d`.
"""
import logging
import re
import threading
import time
from urllib.parse import urlparse, parse_qsl, urlencode

import requests

log = logging.getLogger(__name__)

TTL_OK, TTL_FAIL = 6 * 3600, 900
MAX_IMAGES = 30
# (lscr.io/linuxserver/x wordt in parse_ref ghcr.io/linuxserver/x)
# register-naam in de image -> (host van de API, hosts waar een token mag worden gehaald)
REGISTRIES = {
    "docker.io": ("registry-1.docker.io", {"auth.docker.io"}),
    "ghcr.io": ("ghcr.io", {"ghcr.io"}),
    "quay.io": ("quay.io", {"quay.io"}),
    "gcr.io": ("gcr.io", {"gcr.io"}),
    "mcr.microsoft.com": ("mcr.microsoft.com", set()),
}
ACCEPT = ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
                    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"])
IMG_RE = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,199}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_cache = {}
_lock = threading.Lock()


def parse_ref(image):
    """'nginx' -> ('docker.io','library/nginx','latest'). None als het geen tag-verwijzing is (vastgepind op digest, ongeldig)."""
    image = (image or "").strip().lower()
    if not IMG_RE.match(image) or "@" in image or image.startswith("sha256:"):
        return None
    parts = image.split("/")
    reg = "docker.io"
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        reg = parts.pop(0)
    path = "/".join(parts)
    tag = "latest"
    if ":" in path.split("/")[-1]:
        path, tag = path.rsplit(":", 1)
    if not path or not re.match(r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$", path) or not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$", tag):
        return None
    if reg == "lscr.io":
        reg = "ghcr.io"
    if reg == "docker.io" and "/" not in path:
        path = "library/" + path
    return reg, path, tag


def _token(realm_hosts, www):
    """Token halen bij de dienst uit WWW-Authenticate, maar alleen bij een host die we vooraf toestaan."""
    m = dict(re.findall(r'(\w+)="([^"]*)"', www or ""))
    realm = m.get("realm")
    if not realm:
        return None
    u = urlparse(realm)
    if u.scheme != "https" or u.hostname not in realm_hosts:
        return None
    q = dict(parse_qsl(u.query))
    for k in ("service", "scope"):
        if m.get(k):
            q[k] = m[k]
    r = requests.get("{}://{}{}".format(u.scheme, u.netloc, u.path), params=q, timeout=10, allow_redirects=False)
    if r.status_code != 200:
        return None
    j = r.json() or {}
    return j.get("token") or j.get("access_token")


def registry_digest(reg, path, tag):
    """Digest die de tag nu heeft, of None als dat niet te zien is."""
    host, realm_hosts = REGISTRIES[reg]
    url = "https://{}/v2/{}/manifests/{}".format(host, path, tag)
    h = {"Accept": ACCEPT, "User-Agent": "pve-fleet"}
    try:
        r = requests.head(url, headers=h, timeout=10, allow_redirects=False)
        if r.status_code == 401:
            tok = _token(realm_hosts, r.headers.get("WWW-Authenticate"))
            if not tok:
                return None
            h["Authorization"] = "Bearer " + tok
            r = requests.head(url, headers=h, timeout=10, allow_redirects=False)
        d = r.headers.get("Docker-Content-Digest") if r.status_code == 200 else None
        return d if d and DIGEST_RE.match(d) else None
    except (requests.RequestException, ValueError) as e:
        log.info("register %s: %s", host, e)
        return None


def latest_digest(ref, demo=False, fetch=None):
    key = ref
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < (TTL_OK if hit[1] else TTL_FAIL):
            return hit[1]
    if demo:
        from . import demo as demo_mod
        d = demo_mod.DEMO_DOCKER_LATEST.get("{}/{}:{}".format(*ref))
    else:
        d = (fetch or registry_digest)(*ref)
    with _lock:
        if d or not hit:
            _cache[key] = (time.time(), d)
        else:
            _cache[key] = (time.time(), hit[1])
            d = hit[1]
    return d


def describe(raw, demo=False, fetch=None):
    """raw: [(image, [lokale digests])] uit de gast. Geeft per image {image, installed, latest, update, note}."""
    out = []
    for image, digests in (raw or [])[:MAX_IMAGES]:
        ref = parse_ref(image)
        row = {"image": image[:120], "installed": None, "latest": None, "update": None, "note": None}
        out.append(row)
        local = [d for d in digests if DIGEST_RE.match(d)]
        if not ref:
            row["note"] = "vastgepind of ongeldige naam"
            continue
        if ref[0] not in REGISTRIES:
            row["note"] = "eigen register: niet gecontroleerd"
            continue
        if not local:
            row["note"] = "lokaal gebouwd: geen digest"
            continue
        row["installed"] = local[0][7:19]
        latest = latest_digest(ref, demo, fetch)
        if not latest:
            row["note"] = "register gaf geen antwoord"
            continue
        row["latest"] = latest[7:19]
        row["update"] = latest not in local
        if row["update"]:
            row["installed"] = local[0][7:19]
    out.sort(key=lambda r: (not r["update"], r["image"]))
    return out


def count_updates(rows):
    return sum(1 for r in rows or [] if r.get("update"))
