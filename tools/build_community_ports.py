#!/usr/bin/env python3
"""Reads the web address that each community-scripts container script prints at the end ("http://${IP}:8123") and
writes app/data/community_ports.json: {slug: [scheme, port, path]}. Usage:
    git clone --depth 1 https://github.com/community-scripts/ProxmoxVE /tmp/pve-scripts
    python3 tools/build_community_ports.py /tmp/pve-scripts
These are the default ports of the scripts (MIT licensed project); a port changed after installation is not seen."""
import glob, json, os, re, sys

URL = re.compile(r"(https?)://\$\{?IP\}?(?::(\d{2,5}))?(/[A-Za-z0-9._~/-]{0,60})?")


def main(repo):
    out = {}
    for f in sorted(glob.glob(os.path.join(repo, "ct", "*.sh"))):
        slug = os.path.basename(f)[:-3]
        with open(f, encoding="utf-8", errors="ignore") as fh:
            m = URL.search(fh.read())
        if not m:
            continue
        scheme, port, path = m.group(1), m.group(2), m.group(3) or ""
        port = int(port) if port else (443 if scheme == "https" else 80)
        if not 1 <= port <= 65535:
            continue
        path = path if path not in ("", "/") else ""
        out[slug.lower()] = [scheme, port, path]
    dest = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data", "community_ports.json")
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=0, sort_keys=True)
    print(len(out), "scripts with a web address ->", dest)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
