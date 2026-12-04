#!/usr/bin/env python3
"""Every declared package list installs from the site bundle's package mirror alone
(docs/design/site-bundle.md section 4, item 3).

The package set and where each package comes from are ops/scripts/bundle-packages.py
--json: a role's package variable (`<role>:<variable>`) or a node class's packages
(`node-classes.yaml:<class>`). The set is mirrored with ops/scripts/bundle-apt.sh in
the container ops/goatbuilder/bundle-ubuntu.yaml pins, as `goatbuilder bundle
--ubuntu` does. Then each list is installed in its own container of the same image,
with no network and the mirror as its only package source. A list whose package or
dependency is not in the mirror fails, naming the list; the check exits 1 when any
list fails. A package the Ubuntu archive does not carry (from a third-party apt
source, listed in apt/not-in-archive.txt) is left out of its list's install and
named.

Needs docker and Ubuntu's archive (for the mirror only).

Usage: check-roles-install-offline.py --out DIR [--release 24.04]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def lists(package_set):
    """{list: [package]} from bundle-packages.py --json's {package: [list]}."""
    out = {}
    for pkg, sources in package_set.items():
        for s in sources:
            out.setdefault(s, []).append(pkg)
    return {k: sorted(v) for k, v in sorted(out.items())}


def split(pkgs, absent):
    """The packages to install, and those the archive does not carry."""
    return [p for p in pkgs if p not in absent], [p for p in pkgs if p in absent]


def sources(apt, mount):
    """One deb line per suite of the mirror, with each component it holds."""
    lines = []
    for suite in sorted(p for p in (apt / "dists").glob("*") if p.is_dir()):
        comps = sorted(c.name for c in suite.iterdir() if c.is_dir() and any(c.glob("binary-*")))
        if comps:
            lines.append(f"deb file:{mount} {suite.name} {' '.join(comps)}")
    if not lines:
        sys.exit(f"check-roles-install-offline: {apt} holds no suite under dists/; build the mirror first")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="a directory for the mirror (OUT/apt) and the install scripts")
    ap.add_argument("--release", default="24.04")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    image = yaml.safe_load((ROOT / "ops/goatbuilder/bundle-ubuntu.yaml").read_text())["releases"][a.release]["image"]

    got = subprocess.run([sys.executable, str(ROOT / "ops/scripts/bundle-packages.py"), "--repo", str(ROOT), "--json"], capture_output=True, text=True, check=True)
    package_set = json.loads(got.stdout)
    (out / "packages.txt").write_text("".join(p + "\n" for p in package_set))
    print(f"mirroring {len(package_set)} packages in {image}", flush=True)
    subprocess.run(["docker", "run", "--rm", "-v", f"{out}:/out", "-v", f"{ROOT / 'ops/scripts/bundle-apt.sh'}:/bundle-apt.sh:ro", image, "bash", "/bundle-apt.sh", "/out"], check=True)
    absent = set((out / "apt/not-in-archive.txt").read_text().split())
    deb = "\n".join(sources(out / "apt", "/out/apt")) + "\n"

    failed = []
    for name, pkgs in lists(package_set).items():
        install, third_party = split(pkgs, absent)
        note = f" (not in the Ubuntu archive, left out: {', '.join(third_party)})" if third_party else ""
        if not install:
            print(f"SKIP  {name}: every package is from a third-party source{note}", flush=True)
            continue
        script = out / "install.sh"
        script.write_text("set -e\n"
                          "rm -f /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list /etc/apt/apt.conf.d/docker-gzip-indexes\n"
                          f"cat > /etc/apt/sources.list.d/bundle.list <<'EOF'\n{deb}EOF\n"
                          "apt-get update -qq\n"
                          f"DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends {' '.join(install)} >/dev/null\n")
        r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{out}:/out:ro", image, "bash", "/out/install.sh"], capture_output=True, text=True)
        if r.returncode == 0:
            print(f"ok    {name}: {' '.join(install)}{note}", flush=True)
        else:
            failed.append(name)
            print(f"FAIL  {name}: {' '.join(install)}{note}\n{r.stdout[-2000:]}{r.stderr[-2000:]}", flush=True)
    if failed:
        print(f"{len(failed)} declared list(s) did not install from the mirror alone: {', '.join(failed)}")
        return 1
    print("every declared list installed with no network, from the mirror alone")
    return 0


if __name__ == "__main__":
    sys.exit(main())
