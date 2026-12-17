#!/usr/bin/env python3
"""pkg-minimize-plan.py — what package removal would do on this host, and whether it may.

Runs on the host, reads only: dpkg-query, apt-mark showmanual, the role's pin file,
`apt-get -s purge --no-auto-remove` (the exact command the apply phase runs,
simulated), the same purge with --auto-remove, and `apt-get -s autoremove`. It writes
nothing and takes no apt lock.

Input (JSON on stdin):
  keep        [pattern, ...]   always-kept + diagnostic + role-installed + host extras
  candidates  {group: [pattern, ...]}   the purge groups
  pin_file    path                    the role's apt pin file (absent before the first apply)
Patterns are shell globs on the package name without its architecture.

Output (JSON on stdout): the host's state, the decision and its sha256. The decision
is what a person reviews and approves: the packages purged (with versions), the
packages marked manually installed (those the purge orphans: what the purge with
--auto-remove takes beyond the purge itself, less what `apt-get autoremove` takes
already, plus every keep-list package autoremove would take; never a package of a
kernel other than the running one, so old kernels stay removable), the packages pinned
(earlier purges and this one) and the earlier pins dropped because the package is now
on the keep list (`unpin`, so a role can install it again). The hash covers
only the decision, so the same host in the same state gives the same hash, and any
change to the host's packages gives a new one, which must be reviewed again.

Refusals (exit 1, still printing the report):
  - a package both on the keep list and in a purge group;
  - the purge would take a package not named in a purge group;
  - the purge would take a package on the keep list;
  - the purge would install or upgrade anything;
  - apt-get cannot plan the purge, or its autoremove.
"""
import fnmatch
import hashlib
import json
import os
import platform
import re
import subprocess
import sys

# A kernel version and ABI, whole: 6.8.0-40 in linux-image-6.8.0-40-generic and in
# linux-raspi-tools-6.8.0-40, never 6.8.0-4 of 6.8.0-40.
KVER = re.compile(r"(?<![\d.])\d+\.\d+\.\d+-\d+(?!\d)")
ENV = dict(os.environ, LC_ALL="C", DEBIAN_FRONTEND="noninteractive")


def run(argv):
    return subprocess.run(argv, capture_output=True, text=True, env=ENV)


def installed_packages():
    r = run(["dpkg-query", "-W", "-f", "${binary:Package}\t${Version}\t${db:Status-Abbrev}\n"])
    if r.returncode != 0:
        raise SystemExit(f"pkg-minimize-plan: dpkg-query failed: {r.stderr.strip()}")
    pkgs = {}
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        full, version, status = parts
        # Status-Abbrev: desired, status, error. Installed means status 'i'.
        if len(status) >= 2 and status[1] == "i":
            pkgs[full] = {"name": full.split(":")[0], "version": version}
    return pkgs


def matches(name, patterns):
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def parse_simulation(stdout):
    taken, installs = set(), set()
    for line in stdout.splitlines():
        w = line.split()
        if len(w) < 2:
            continue
        if w[0] in ("Purg", "Remv"):
            taken.add(w[1].split(":")[0])
        elif w[0] == "Inst":
            installs.add(w[1].split(":")[0])
    return taken, installs


def pinned_packages(path):
    """The package names on the Package: line of the role's own pin file."""
    try:
        with open(path) as fh:
            text = fh.read()
    except FileNotFoundError:
        return set()
    names = set()
    for line in text.splitlines():
        if line.startswith("Package:"):
            names.update(line.split(":", 1)[1].split())
    return names


def other_kernel(name, running):
    """True for a linux-* package of a kernel version other than the running one."""
    if not name.startswith("linux-"):
        return False
    m, r = KVER.search(name), KVER.search(running)
    return bool(m) and (r is None or m.group(0) != r.group(0))


def plan(spec, installed, manual, simulate, pinned=frozenset(), running=""):
    keep_pat = spec.get("keep", [])
    groups = spec.get("candidates", {})
    refusals = []

    keep_installed = sorted({p["name"] for p in installed.values() if matches(p["name"], keep_pat)})
    named = {}
    for full, p in sorted(installed.items()):
        hit = [g for g, pats in sorted(groups.items()) if matches(p["name"], pats)]
        if hit:
            named[full] = dict(p, group=hit[0])
    both = sorted({p["name"] for p in named.values()} & set(keep_installed))
    if both:
        refusals.append(f"on the keep list and in a purge group: {', '.join(both)}")
        named = {f: p for f, p in named.items() if p["name"] not in both}

    taken, installs, sim_error = set(), set(), ""
    orphaned, before = set(), set()
    if named:
        r = simulate(sorted(named))
        if r.returncode != 0:
            sim_error = (r.stderr or r.stdout).strip()
            refusals.append(f"apt-get cannot plan the purge: {sim_error}")
        else:
            taken, installs = parse_simulation(r.stdout)
            ra = simulate(sorted(named), "purge-auto")
            rb = simulate([], "autoremove")
            if ra.returncode != 0 or rb.returncode != 0:
                bad = ra if ra.returncode != 0 else rb
                sim_error = (bad.stderr or bad.stdout).strip()
                refusals.append(f"apt-get cannot plan the autoremove: {sim_error}")
            else:
                with_auto, _ = parse_simulation(ra.stdout)
                before, _ = parse_simulation(rb.stdout)
                orphaned = with_auto - taken - before
    if not named:
        rb = simulate([], "autoremove")
        if rb.returncode != 0:
            sim_error = (rb.stderr or rb.stdout).strip()
            refusals.append(f"apt-get cannot plan the autoremove: {sim_error}")
        else:
            before, _ = parse_simulation(rb.stdout)
    # After the purge, autoremove would take what it takes now plus what the purge orphans.
    keep_autoremoved = {n for n in (before | orphaned) if n in set(keep_installed)}
    named_names = {p["name"] for p in named.values()}
    unnamed = sorted(taken - named_names)
    keep_taken = sorted(taken & set(keep_installed))
    if unnamed:
        refusals.append(f"the purge would also take packages no purge group names: {', '.join(unnamed)}")
    if keep_taken:
        refusals.append(f"the purge would take keep-list packages: {', '.join(keep_taken)}")
    if installs:
        refusals.append(f"the purge would install or upgrade: {', '.join(sorted(installs))}")

    # Marked manual: what the purge orphans, and every keep-list package autoremove would
    # take. A later `apt autoremove` (mgmt-host-baseline.yml runs one) then takes nothing
    # more because of this purge and nothing on the keep list. A package of a kernel other
    # than the running one is never marked: old kernels stay removable, so /boot does not
    # fill.
    unpin = sorted(n for n in pinned if matches(n, keep_pat))
    decision = {
        "purge": [{"package": f, "version": p["version"], "group": p["group"]}
                  for f, p in sorted(named.items())],
        "mark_manual": sorted(n for n in (orphaned | keep_autoremoved) - manual
                              if not other_kernel(n, running)),
        "pin_never_install": sorted((set(pinned) - set(unpin)) | named_names),
        "unpin": unpin,
        "install_recommends": False,
    }
    digest = hashlib.sha256(json.dumps(decision, sort_keys=True, separators=(",", ":"))
                            .encode()).hexdigest()
    return {
        "schema": "goat-pkg-minimize-plan/v3",
        "decision": decision,
        "sha256": digest,
        "refusals": refusals,
        "simulation": {"taken": sorted(taken), "unnamed": unnamed, "keep_taken": keep_taken,
                       "installs": sorted(installs), "error": sim_error,
                       "orphaned": sorted(orphaned), "autoremovable_before": sorted(before)},
        "keep_installed": keep_installed,
    }


def host_state(installed):
    listing = "\n".join(f"{f}\t{p['version']}" for f, p in sorted(installed.items()))
    osr = {}
    try:
        with open("/etc/os-release") as fh:
            for line in fh:
                k, _, v = line.strip().partition("=")
                osr[k] = v.strip('"')
    except OSError:
        pass
    return {"kernel": platform.release(), "machine": platform.machine(),
            "os": osr.get("PRETTY_NAME", ""), "installed_count": len(installed),
            "installed_sha256": hashlib.sha256(listing.encode()).hexdigest()}


def main():
    spec = json.load(sys.stdin)
    installed = installed_packages()
    r = run(["apt-mark", "showmanual"])
    manual = set(r.stdout.split()) if r.returncode == 0 else set()

    def simulate(pkgs, mode="purge"):
        base = ["apt-get", "-s", "-o", "Debug::NoLocking=1"]
        if mode == "autoremove":
            return run([*base, "autoremove", "-y"])
        flag = "--auto-remove" if mode == "purge-auto" else "--no-auto-remove"
        return run([*base, "purge", flag, "-y", *pkgs])

    pinned = pinned_packages(spec["pin_file"]) if spec.get("pin_file") else set()
    out = plan(spec, installed, manual, simulate, pinned, platform.release())
    out["host"] = host_state(installed)
    json.dump(out, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 1 if out["refusals"] else 0


if __name__ == "__main__":
    sys.exit(main())
