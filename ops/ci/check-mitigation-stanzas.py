#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-mitigation-stanzas.py: every component declares how its exposure is removed.

ADR 1340 decision 1 (docs/design/rapid-vulnerability-response.md section 2). Each
component of ops/pins/fleet-pins.yaml carries a `mitigation:` stanza:

  exposure   public | partner | mesh | site-lan | none
  switch     stop | firewall-close | route-off | feature-off | credential-revoke
  <argument> the switch's argument: service (stop), ports (firewall-close),
             route (route-off), setting (feature-off), credential (credential-revoke)
  play       {playbook: <file under ops/ansible/>, throw: [tags], lift: [tags]}
  degrades   what stops working while the switch is thrown, one sentence
  verify     the command that shows the switch is thrown, run on each host
  drill      null, or the path of the last drill's record (a YAML file with
             finished_at: <ISO 8601 time>), written by the tool

A component whose exposure is `none` declares that and nothing else.

Reported: a component with no stanza; a missing or unknown field; an exposure or
switch outside the lists; a switch without its argument; a play that does not exist
or lacks a throw or lift tag; no drill; a drill record that does not exist; a drill
that finished before the last commit to the component's stanza (its drill: line left out)
or its deploy_playbook
(in a shallow clone that history is missing, and the drill's age is reported as unread).

Until every component has a stanza this reports and exits 0 (ADR 1340: "the check
reports what is missing and does not refuse"). --strict exits 1 on any finding.

Usage:
  ops/ci/check-mitigation-stanzas.py [--repo DIR] [--strict]
Exit: 0 reported (or clean) · 1 a finding under --strict · 2 an input cannot be read.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys
from typing import NamedTuple

import yaml

PINS = "ops/pins/fleet-pins.yaml"
EXPOSURES = ("public", "partner", "mesh", "site-lan", "none")
SWITCH_ARGUMENT = {
    "stop": "service",
    "firewall-close": "ports",
    "route-off": "route",
    "feature-off": "setting",
    "credential-revoke": "credential",
}
REQUIRED = ("exposure", "switch", "play", "degrades", "verify", "drill")
PLAY_KEYS = ("playbook", "throw", "lift")


class Finding(NamedTuple):
    component: str
    kind: str
    detail: str

    def __str__(self):
        return f"{self.component}: {self.kind}: {self.detail}"


class Unreadable(Exception):
    pass


def _tags_in(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "tags":
                if isinstance(v, str):
                    out.update(t.strip() for t in v.split(","))
                elif isinstance(v, list):
                    out.update(str(t) for t in v)
            else:
                _tags_in(v, out)
    elif isinstance(node, list):
        for v in node:
            _tags_in(v, out)
    return out


def _stanza_ranges(text, component):
    """1-based (first, last) line ranges of the component's mitigation: stanza, without its
    drill: line: the tool writes that line after the drill finishes, so it never dates the stanza."""
    lines = text.splitlines()
    try:
        i = lines.index(f"  {component}:") + 1
    except ValueError:
        return []
    while i < len(lines) and lines[i] != "    mitigation:":
        if re.match(r"^  [A-Za-z0-9_-]+:", lines[i]):
            return []
        i += 1
    if i == len(lines):
        return []
    keep = [i]
    for j in range(i + 1, len(lines)):
        if lines[j].startswith("      "):
            if not lines[j].startswith("      drill:"):
                keep.append(j)
        elif lines[j].strip():
            break
    ranges = []
    for n in keep:
        if ranges and ranges[-1][1] == n:
            ranges[-1][1] = n + 1
        else:
            ranges.append([n + 1, n + 1])
    return [tuple(r) for r in ranges]


def _git_time(repo, *args):
    """Commit time of the newest commit touching what args name, or None outside git."""
    r = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%cI", *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    out = r.stdout.strip().splitlines()
    # `git log -L` prints the diff after the format line; the time is the first line.
    return datetime.datetime.fromisoformat(out[0]) if out and out[0] else None


def _parse_time(value):
    if isinstance(value, datetime.datetime):
        t = value
    else:
        t = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def _check_drill(repo, name, entry, stanza, text, out):
    drill = stanza.get("drill")
    if drill is None:
        out.append(Finding(name, "no-drill", "no drill has thrown and lifted this switch"))
        return
    path = os.path.join(repo, str(drill))
    if not os.path.isfile(path):
        out.append(Finding(name, "missing-drill-record", f"drill names {drill}, which does not exist"))
        return
    try:
        with open(path) as f:
            finished = _parse_time(yaml.safe_load(f)["finished_at"])
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError):
        out.append(Finding(name, "missing-drill-record", f"{drill} has no readable finished_at"))
        return
    shallow = subprocess.run(["git", "-C", repo, "rev-parse", "--is-shallow-repository"],
                             capture_output=True, text=True).stdout.strip()
    if shallow == "true":
        # A shallow clone dates every file to its oldest fetched commit: not judged.
        out.append(Finding(name, "drill-age-unread", "shallow clone: the stanza's and play's history is not here"))
        return
    changed = []
    ranges = _stanza_ranges(text, name)
    if ranges:
        t = _git_time(repo, *[f"-L{a},{b}:{PINS}" for a, b in ranges])
        if t:
            changed.append(("its mitigation: stanza", t))
    play = entry.get("deploy_playbook")
    if play:
        t = _git_time(repo, "--", f"ops/ansible/{play}")
        if t:
            changed.append((f"ops/ansible/{play}", t))
    for what, t in changed:
        if t > finished:
            out.append(Finding(name, "stale-drill",
                               f"drill finished {finished.isoformat()}, before {what} changed at {t.isoformat()}"))
            return


def _check_stanza(repo, name, entry, text, out):
    stanza = entry.get("mitigation")
    if stanza is None:
        out.append(Finding(name, "missing-stanza", "no mitigation: stanza"))
        return
    if not isinstance(stanza, dict):
        out.append(Finding(name, "missing-field", "mitigation: is not a mapping"))
        return
    exposure = stanza.get("exposure")
    if exposure not in EXPOSURES:
        out.append(Finding(name, "bad-exposure", f"exposure {exposure!r} is not one of {', '.join(EXPOSURES)}"))
    if exposure == "none":
        extra = sorted(set(stanza) - {"exposure"})
        if extra:
            out.append(Finding(name, "unknown-field", f"exposure none declares nothing else; found {', '.join(extra)}"))
        return
    for field in REQUIRED:
        if field not in stanza:
            out.append(Finding(name, "missing-field", f"no {field}"))
    switch = stanza.get("switch")
    argument = SWITCH_ARGUMENT.get(switch)
    if "switch" in stanza and argument is None:
        out.append(Finding(name, "bad-switch", f"switch {switch!r} is not one of {', '.join(SWITCH_ARGUMENT)}"))
    if argument and not stanza.get(argument):
        out.append(Finding(name, "missing-switch-argument", f"switch {switch} needs {argument}"))
    allowed = set(REQUIRED) | ({argument} if argument else set())
    extra = sorted(set(stanza) - allowed)
    if extra:
        out.append(Finding(name, "unknown-field", ", ".join(extra)))
    for field in ("degrades", "verify"):
        if field in stanza and not (isinstance(stanza[field], str) and stanza[field].strip()):
            out.append(Finding(name, "missing-field", f"{field} is empty"))
    play = stanza.get("play")
    if "play" in stanza:
        if not isinstance(play, dict) or any(k not in play for k in PLAY_KEYS):
            out.append(Finding(name, "missing-field", "play needs playbook, throw and lift"))
        else:
            base = os.path.realpath(os.path.join(repo, "ops/ansible"))
            path = os.path.realpath(os.path.join(base, str(play["playbook"])))
            if os.path.commonpath([base, path]) != base:
                out.append(Finding(name, "missing-play", f"{play['playbook']} is not under ops/ansible/"))
            elif not os.path.isfile(path):
                out.append(Finding(name, "missing-play", f"ops/ansible/{play['playbook']} does not exist"))
            else:
                try:
                    with open(path) as f:
                        tags = _tags_in(yaml.safe_load(f), set())
                except (OSError, yaml.YAMLError) as e:
                    raise Unreadable(f"ops/ansible/{play['playbook']}: {e}") from e
                for key in ("throw", "lift"):
                    wanted = play[key] if isinstance(play[key], list) else [play[key]]
                    if not wanted:
                        out.append(Finding(name, "missing-field", f"play {key} names no tag"))
                    for tag in wanted:
                        if str(tag) not in tags:
                            out.append(Finding(name, "missing-tag", f"{key} tag {tag} is not in ops/ansible/{play['playbook']}"))
    if "drill" in stanza:
        _check_drill(repo, name, entry, stanza, text, out)


def findings(repo):
    path = os.path.join(repo, PINS)
    try:
        with open(path) as f:
            text = f.read()
        doc = yaml.safe_load(text)
    except (OSError, yaml.YAMLError) as e:
        raise Unreadable(f"{PINS}: {e}") from e
    components = (doc or {}).get("components")
    if not isinstance(components, dict):
        raise Unreadable(f"{PINS}: no components: mapping")
    out = []
    for name, entry in components.items():
        _check_stanza(repo, name, entry or {}, text, out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    ap.add_argument("--strict", action="store_true", help="exit 1 on any finding")
    a = ap.parse_args(argv)
    try:
        found = findings(a.repo)
    except Unreadable as e:
        print(f"check-mitigation-stanzas: cannot read: {e}", file=sys.stderr)
        return 2
    with open(os.path.join(a.repo, PINS)) as f:
        total = len(yaml.safe_load(f)["components"])
    missing = {f.component for f in found if f.kind == "missing-stanza"}
    for f in found:
        print(f)
    print(f"check-mitigation-stanzas: {total - len(missing)} of {total} components declare a mitigation; "
          f"{len(found)} finding(s){'' if a.strict else ' (report only: ADR 1340 decision 1)'}")
    return 1 if (a.strict and found) else 0


if __name__ == "__main__":
    sys.exit(main())
