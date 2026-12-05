#!/usr/bin/env python3
"""Pin one component for one member group of a goatlite, as a deviation in ops/pins/lite-pins.yaml.

    lite-pins-member-deviation.py <component> <member> <value> <reason>

Run from the root of a checkout. A member group's own vars.yml may not pin a
governed variable: `goatbuilder pins` refuses it, because vars.yml sorts after
the generated pins.yml and would shadow it. The value goes into the pin table
instead, as a deviation scoped to the member. A member `value:` deviation names
what its goatnet resolves the component to without it (`over:`, ADR 1256), or
pins refuses it (GB-358); that token is computed here from the same tables
`goatbuilder pins` reads, never typed.

The entry is written under the component's `deviations:` in lite-pins.yaml,
replacing an earlier entry for the same member, so a second run changes nothing.
The file is checked to parse, and the member's deviation to pass the GB-357/358
check, before it is written. Exit 1, writing nothing, names what is wrong.
"""
import re
import sys
from pathlib import Path

import yaml

REPO = Path.cwd()
sys.path.insert(0, str(REPO / "ops/consistency/python"))
from goat_consistency import resolve  # noqa: E402

LITE = REPO / "ops/pins/lite-pins.yaml"
FLEET = REPO / "ops/pins/fleet-pins.yaml"


def die(msg):
    print(f"lite-pins-member-deviation: {msg}", file=sys.stderr)
    sys.exit(1)


def main(argv):
    if len(argv) != 4:
        die("usage: lite-pins-member-deviation.py <component> <member> <value> <reason>")
    comp, member, value, reason = argv
    fleet = (yaml.safe_load(FLEET.read_text()) or {}).get("components") or {}
    if comp not in fleet:
        die(f"'{comp}' is no component of {FLEET.relative_to(REPO)}")
    lite = yaml.safe_load(LITE.read_text()) or {}
    member_of = {m: g for g, spec in (lite.get("goatnets") or {}).items() for m in (spec or {}).get("members") or []}
    if member not in member_of:
        die(f"'{member}' is a member of no goatnet in {LITE.relative_to(REPO)}; add it to the goatnet's members first")
    lite_devs = (((lite.get("components") or {}).get(comp) or {}).get("deviations") or {})
    goatnet = member_of[member]
    over = resolve.goatnet_resolution({"fleet": fleet[comp].get("fleet"), "deviations": lite_devs}, goatnet)

    entry = [f"      {member}:", f"        value: \"{value}\"", f"        {resolve.over_line(over)}",
             "        reason: >-", f"          {reason}"]
    lines = LITE.read_text().split("\n")
    start = next((i for i, ln in enumerate(lines) if ln == f"  {comp}:"), None)
    if start is None:
        # The component carries no deviation yet: its block, at the end of components:.
        lines = [("components:" if ln == "components: {}" else ln) for ln in lines]
        while lines and lines[-1] == "":
            lines.pop()
        lines += [f"  {comp}:", "    deviations:"] + entry + [""]
    else:
        stop = next((k for k in range(start + 1, len(lines))
                     if re.match(r"^  [a-z0-9-]+:\s*$", lines[k]) or re.match(r"^[a-z]", lines[k])), len(lines))
        devs = next((k for k in range(start + 1, stop) if lines[k] == "    deviations:"), None)
        if devs is None:
            die(f"'{comp}' in {LITE.relative_to(REPO)} has no `deviations:` line under it")
        old = next((k for k in range(devs + 1, stop) if lines[k] == f"      {member}:"), None)
        if old is not None:
            end = next((k for k in range(old + 1, stop) if not lines[k].startswith("        ")), stop)
            del lines[old:end]
        lines[devs + 1:devs + 1] = entry
    text = "\n".join(lines)

    table = yaml.safe_load(text) or {}
    spec = dict(fleet[comp], deviations=((table.get("components") or {}).get(comp) or {}).get("deviations") or {})
    got = spec["deviations"].get(member) or {}
    if got.get("value") != value or str(got.get("over")) != over:
        die(f"the written entry does not read back as value {value!r}, over {over!r}: {got!r}")
    try:
        resolve.check_member_over(table.get("goatnets") or {}, {comp: spec}, member_of)
    except resolve.SchemaError as e:
        die(f"{e}; nothing was written")
    LITE.write_text(text)
    print(f"{comp}: deviations.{member} value {value} over {over} ({LITE.relative_to(REPO)})")


if __name__ == "__main__":
    main(sys.argv[1:])
