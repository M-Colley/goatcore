#!/usr/bin/env python3
"""check-netbird-client-digests.py: every netbird client version pinned has both release digests.

    ops/ci/check-netbird-client-digests.py [--root DIR] [--values DIR]... [--version V]...

The netbird-client-pin role installs NetBird's release .deb on a host whose apt
repository lacks the pinned version, and only when its
netbird_client_pin_deb_sha256 table declares that version's digest for the
host's architecture; with no digest the role refuses and the stand-up stops.
This reads that table from ops/ansible/roles/netbird-client-pin/defaults/main.yml
and checks, for amd64 and arm64:

  * the VM harness's pin (NB_VERSION= in ops/e2e/vm/founder.sh);
  * every non-empty `netbird_version:` in a YAML file under ops/ansible;
  * every `netbird_version:` in a YAML file under each --values DIR, so a
    deployment's overlay can run the same check on its own group_vars;
  * each --version V.

A version without both digests is printed with where it is pinned and the
release file its digests come from. Exit 0 when every version has both, 1 when
one does not, 2 on a usage error.
"""

import argparse
import os
import re
import sys

import yaml

ARCHES = ("amd64", "arm64")
ROLE_DEFAULTS = "ops/ansible/roles/netbird-client-pin/defaults/main.yml"
HARNESS = "ops/e2e/vm/founder.sh"
RELEASE = "https://github.com/netbirdio/netbird/releases/download/v{v}/netbird_{v}_checksums.txt"
YAML_PIN = re.compile(r"""^\s*netbird_version:\s*["']?([^"'\s#]*)["']?\s*(?:#.*)?$""")
SHELL_PIN = re.compile(r"""^\s*NB_VERSION=["']?([0-9][^"'\s#]*)""")


def pins_in(path, pattern, shown):
    found = []
    try:
        with open(path, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                m = pattern.match(line)
                if m and m.group(1):
                    found.append((m.group(1), f"{shown}:{n}"))
    except (OSError, UnicodeDecodeError):
        # This scan is best effort. Keep the pins already read and continue with other files.
        pass
    return found


def yaml_pins(top, shown_from):
    found = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(files):
            if f.endswith((".yml", ".yaml")):
                p = os.path.join(d, f)
                found += pins_in(p, YAML_PIN, os.path.relpath(p, shown_from))
    return found


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    ap.add_argument("--values", action="append", default=[])
    ap.add_argument("--version", action="append", default=[])
    a = ap.parse_args(argv)

    defaults = os.path.join(a.root, ROLE_DEFAULTS)
    try:
        with open(defaults, encoding="utf-8") as fh:
            table = (yaml.safe_load(fh) or {}).get("netbird_client_pin_deb_sha256") or {}
    except OSError as e:
        print(f"check-netbird-client-digests: cannot read {ROLE_DEFAULTS}: {e}", file=sys.stderr)
        return 2
    table = {str(k): v or {} for k, v in table.items()}

    pins = pins_in(os.path.join(a.root, HARNESS), SHELL_PIN, HARNESS)
    pins += yaml_pins(os.path.join(a.root, "ops/ansible"), a.root)
    for v in a.values:
        if not os.path.isdir(v):
            print(f"check-netbird-client-digests: --values {v} is not a directory", file=sys.stderr)
            return 2
        pins += yaml_pins(v, os.path.dirname(os.path.abspath(v)))
    pins += [(v, "--version") for v in a.version]

    where = {}
    for v, at in pins:
        where.setdefault(v, []).append(at)
    bad = 0
    for v in sorted(where):
        missing = [arch for arch in ARCHES if not re.fullmatch(r"[0-9a-f]{64}", str(table.get(v, {}).get(arch, "")))]
        if missing:
            bad += 1
            print(f"FAIL netbird {v}: no {' or '.join(missing)} digest in {ROLE_DEFAULTS} "
                  f"(pinned at {', '.join(where[v])}); add both from {RELEASE.format(v=v)}")
        else:
            print(f"ok   netbird {v}: amd64 and arm64 digests declared ({len(where[v])} pin(s))")
    print(f"check-netbird-client-digests: {len(where)} version(s), {bad} without both digests")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
