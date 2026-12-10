#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# rehearsal_gate.py — a goatnet runs a rehearsed component only at a digest its
# latest passing lab rehearsal tested (error GB-397).
#
# A deployment that rehearses a change in the lab before a goatnet takes it
# turns the gate on in its ladder (ops/release/ladder.yaml: `rehearsals:
# required`) and records the exact image digests each rehearsal ran, one file
# per rehearsal, in ops/release/rehearsals/<name>.yaml:
#
#   rehearsal: enc-wave1            # the change rehearsed; several files may share it
#   result: pass                    # pass | fail | retired; only pass governs
#   recorded: "2026-12-10"          # ISO date; the newest passing record per component wins
#   goatnets: [zagros_dev]          # fleet-pins goatnets the record governs
#   components:
#     app:                          # a fleet-pins component
#       digest: sha256:...          # the digest the rehearsal deployed and probed
#       rollback: [sha256:...]      # digests a rollback may put back (allowed too)
#       evidence: "job name, steps" # what tested it; read by people, not by the gate
#
# The rule does not depend on the play. The gate asks Ansible which hosts the
# run targets and what each host's variables are: it runs ansible-inventory
# --list with the run's own -i, -l and -e arguments, passed through verbatim
# (no -i: the ansible.cfg inventory), from the run's directory as playbook dir,
# so group_vars/all, group and host vars and -e precedence are Ansible's own.
# A run with no -l is judged on every host its inventory resolves; the
# limit is only ever the run's own -l (deploy-component.sh and goatbuilder pass
# -l <group> with their -e target), never anything from the environment.
# For every targeted host in a member group of a governed goatnet, each
# component the newest governing record names must have its image variable
# defined there and set to the record's digest or one of its rollback digests.
#
# Fails closed:
#   - `rehearsals: required` with no records directory, or no record in it;
#   - a record that cannot be read, has an unknown result, or names a goatnet
#     or component fleet-pins does not declare;
#   - ansible-inventory failing, or its output unreadable;
#   - a gated image variable undefined for a targeted host of a governed
#     goatnet (the play would take a role default the gate cannot see).
# Passes: no `rehearsals:` key and no records directory (no records configured);
# a run that targets no host of a governed goatnet; listing and check-only runs.
#
# Usage:
#   rehearsal_gate.py play --repo R -- <ansible-playbook args>
#     exit 0 pass, 1 refused, 2 the records cannot be read. One JSON object per
#     decision on stdout.

import datetime
import json
import os
import re
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - the deploy toolchain installs PyYAML
    sys.exit("rehearsal_gate.py needs PyYAML")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ladder_gate  # noqa: E402  (finds the member groups as the ladder gate does)

CODE = "GB-397"
RECORDS = "ops/release/rehearsals"
RESULTS = {"pass", "fail", "retired"}
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class RecordError(Exception):
    pass


def _load(path):
    with open(path) as f:
        return yaml.safe_load(f) or {}


def _short(d):
    return d.split(":", 1)[-1][:12] if d else "(none)"


def configured(repo):
    try:
        ladder = _load(os.path.join(repo, "ops/release/ladder.yaml"))
    except FileNotFoundError:
        return False
    except yaml.YAMLError as e:
        raise RecordError("ops/release/ladder.yaml: not YAML (%s)" % str(e).splitlines()[0])
    req = (ladder or {}).get("rehearsals")
    if req not in (None, "required"):
        raise RecordError("ops/release/ladder.yaml: rehearsals: must be required (or absent), not %r" % req)
    return req == "required"


def load_records(repo, pins):
    """Every passing record. Raises RecordError on anything the gate cannot trust."""
    required = configured(repo)
    d = os.path.join(repo, RECORDS)
    if not os.path.isdir(d):
        if required:
            raise RecordError("ops/release/ladder.yaml sets rehearsals: required, but %s does not exist" % RECORDS)
        return []
    goatnets = set(pins.get("goatnets") or {})
    comps = set(pins.get("components") or {})
    out, seen = [], 0
    for name in sorted(os.listdir(d)):
        if name.startswith("."):
            continue
        path = os.path.join(RECORDS, name)
        if not name.endswith((".yaml", ".yml")):
            raise RecordError("%s: not a .yaml record" % path)
        seen += 1
        try:
            rec = _load(os.path.join(repo, path))
        except yaml.YAMLError as e:
            raise RecordError("%s: not YAML (%s)" % (path, str(e).splitlines()[0]))
        if not isinstance(rec, dict):
            raise RecordError("%s: not a mapping" % path)
        if rec.get("result") not in RESULTS:
            raise RecordError("%s: result %r is not one of %s" % (path, rec.get("result"), ", ".join(sorted(RESULTS))))
        for key in ("rehearsal", "recorded", "goatnets", "components"):
            if not rec.get(key):
                raise RecordError("%s: a record needs %s" % (path, key))
        if not isinstance(rec["goatnets"], list) or not isinstance(rec["components"], dict):
            raise RecordError("%s: goatnets is a list and components a mapping" % path)
        for g in rec["goatnets"]:
            if g not in goatnets:
                raise RecordError("%s: goatnet %s is not a goatnet of ops/pins/fleet-pins.yaml" % (path, g))
        for comp, spec in rec["components"].items():
            if comp not in comps:
                raise RecordError("%s: component %s is not a component of ops/pins/fleet-pins.yaml" % (path, comp))
            if not isinstance(spec, dict) or not DIGEST.match(str(spec.get("digest", ""))):
                raise RecordError("%s: component %s needs digest: sha256:<64 hex>" % (path, comp))
            rb = spec.get("rollback") or []
            if not isinstance(rb, list) or not all(DIGEST.match(str(x)) for x in rb):
                raise RecordError("%s: component %s rollback is a list of sha256:<64 hex>" % (path, comp))
        try:
            rec["_date"] = datetime.date.fromisoformat(str(rec["recorded"]))
        except ValueError:
            raise RecordError("%s: recorded %r is not an ISO date" % (path, rec["recorded"]))
        rec["_path"] = path
        if rec["result"] == "pass":
            out.append(rec)
    if required and not seen:
        raise RecordError("ops/release/ladder.yaml sets rehearsals: required, but %s holds no record" % RECORDS)
    return out


def governing(records, goatnet):
    """component -> the newest passing record that names it and governs the goatnet."""
    out = {}
    for rec in records:
        if goatnet not in rec["goatnets"]:
            continue
        for comp in rec["components"]:
            best = out.get(comp)
            if best is None or (rec["_date"], rec["_path"]) > (best["_date"], best["_path"]):
                out[comp] = rec
    return out


def decide(rec, comp, goatnet, group, digest):
    spec = rec["components"][comp]
    want = spec["digest"]
    rollback = list(spec.get("rollback") or [])
    base = {"component": comp, "goatnet": goatnet, "group": group, "digest": digest,
            "rehearsed": want, "record": rec["_path"], "code": CODE}
    if digest == want:
        return dict(base, decision="pass", message="rehearsal: %s %s is the digest %s rehearsed (%s)"
                    % (comp, _short(digest), rec["rehearsal"], rec["_path"]))
    if digest in rollback:
        return dict(base, decision="pass", message="rehearsal: %s %s is a rollback digest of %s (%s)"
                    % (comp, _short(digest), rec["rehearsal"], rec["_path"]))
    return dict(base, decision="refuse",
                message=("%s rehearsal: %s on %s is pinned to %s, but %s (%s) rehearsed %s%s. "
                         "Pin the rehearsed digest, or rehearse this one and record it"
                         % (CODE, comp, group, digest, rec["rehearsal"], rec["_path"], want,
                            " (rollback: %s)" % ", ".join(rollback) if rollback else "")))


PASS_FLAGS = {"-i": True, "--inventory": True, "--inventory-file": True,
              "-l": True, "--limit": True, "-e": True, "--extra-vars": True}


def passthrough(args):
    """The run's -i, -l and -e arguments, verbatim, in order."""
    out = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in PASS_FLAGS:
            out.extend(args[i:i + 2])
            i += 2
            continue
        flag = a.split("=", 1)[0]
        if a.startswith("--") and "=" in a and flag in PASS_FLAGS:
            out.append(a)
        elif not a.startswith("--") and a[:2] in ("-i", "-l", "-e") and len(a) > 2:
            out.append(a)
        i += 1
    return out


def ansible_inventory(args, cwd):
    import subprocess
    passed = passthrough(args)
    cmd = ["ansible-inventory", "--playbook-dir", cwd] + passed + ["--list"]
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RecordError("ansible-inventory could not run (%s)" % e)
    if p.returncode != 0:
        raise RecordError("ansible-inventory failed (exit %d): %s" % (p.returncode, (p.stderr.strip().splitlines() or [""])[-1]))
    try:
        inv = json.loads(p.stdout)
    except ValueError:
        raise RecordError("ansible-inventory printed no JSON")
    return inv


def host_groups(inv):
    """host -> every group it is in, children included."""
    def hosts_of(g, seen):
        if g in seen:
            return set()
        seen.add(g)
        node = inv.get(g) or {}
        out = set(node.get("hosts") or [])
        for c in node.get("children") or []:
            out |= hosts_of(c, seen)
        return out
    out = {}
    for g in inv:
        if g == "_meta":
            continue
        for h in hosts_of(g, set()):
            out.setdefault(h, set()).add(g)
    return out


def play_decisions(repo, args, cwd):
    if any(a in ladder_gate.NON_MUTATING for a in args):
        return []
    pins = ladder_gate.fleet(repo)
    records = load_records(repo, pins)
    if not records:
        return []
    comps = pins.get("components") or {}
    member_of = {m: g for g, spec in (pins.get("goatnets") or {}).items() for m in (spec.get("members") or [])}
    inv = ansible_inventory(args, cwd)
    hostvars = (inv.get("_meta") or {}).get("hostvars") or {}
    out = []
    for host, groups in sorted(host_groups(inv).items()):
        for grp in sorted(g for g in groups if g in member_of):
            goatnet = member_of[grp]
            for comp, rec in sorted(governing(records, goatnet).items()):
                var = (comps.get(comp) or {}).get("var")
                if not var:
                    continue
                hv = hostvars.get(host) or {}
                if var not in hv:
                    out.append({"decision": "refuse", "code": CODE, "component": comp, "goatnet": goatnet,
                                "group": grp, "host": host,
                                "message": ("%s rehearsal: %s on %s (%s): %s is not defined in the inventory, so the "
                                            "play would take a role default the gate cannot judge against %s. "
                                            "Pin it in the group's pins" % (CODE, comp, host, grp, var, rec["_path"]))})
                    continue
                d = decide(rec, comp, goatnet, "%s (%s)" % (host, grp), ladder_gate.digest_of(str(hv[var])))
                d["host"] = host
                out.append(d)
    return out


def main(argv):
    if not argv or argv[0] != "play" or "--repo" not in argv:
        sys.stderr.write("usage: rehearsal_gate.py play --repo R -- <ansible-playbook args>\n")
        return 2
    i = argv.index("--repo")
    repo = argv[i + 1]
    rest = argv[i + 2:]
    rest = rest[1:] if rest[:1] == ["--"] else rest
    try:
        ds = play_decisions(repo, rest, os.getcwd())
    except RecordError as e:
        print(json.dumps({"decision": "refuse", "code": CODE, "message": "%s rehearsal: %s" % (CODE, e)}))
        return 2
    except (OSError, yaml.YAMLError, TypeError, ValueError, KeyError, AttributeError) as e:
        print(json.dumps({"decision": "refuse", "code": CODE,
                          "message": "%s rehearsal: the gate could not read its inputs (%s: %s)"
                                     % (CODE, type(e).__name__, e)}))
        return 2
    for d in ds:
        print(json.dumps(d))
    return 1 if any(d["decision"] == "refuse" for d in ds) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
