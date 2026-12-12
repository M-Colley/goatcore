#!/usr/bin/env python3
"""ops/ansible/tests/textfile-dir/test_textfile_writers_share_dir.py: every
textfile writer role takes its directory from node_exporter_textfile_host_dir.

node-exporter reads one textfile directory. Where it runs in the goat-obs
stack, that directory is /opt/<site>-obs/expected-vendors/textfile, not the
node-exporter role's default /var/lib/node_exporter/textfile. A writer whose
default is a literal path keeps writing to the default on such a host, and its
series never reach Prometheus while the scrape target stays up. With every
writer defaulting to node_exporter_textfile_host_dir, a deployment sets that
one variable and the reader and every writer agree.

This test fails when:
  1. a role default other than node_exporter_textfile_host_dir itself holds a
     literal /var/lib/node_exporter/ path without naming
     node_exporter_textfile_host_dir;
  2. a static systemd unit under a role's files/ names a
     /var/lib/node_exporter/ path in ReadWritePaths (a unit that sandboxes a
     writer must be a template that takes the writer's directory);
  3. a role template or file (a writer script, for example) sets a
     /var/lib/node_exporter/ path on a line that is not a comment and takes
     no variable: no `{{ ... }}` and no `${VAR:-...}` fallback.

Run: python3 ops/ansible/tests/textfile-dir/test_textfile_writers_share_dir.py
Exit 0 = pass, 1 = fail.
"""
from __future__ import annotations

import pathlib
import re
import sys

try:
    import yaml
except ImportError:
    sys.stderr.write("pip install pyyaml\n")
    sys.exit(2)

ROOT = pathlib.Path(__file__).resolve().parents[2]
ROLES = ROOT / "roles"
SHARED = "node_exporter_textfile_host_dir"
LITERAL = "/var/lib/node_exporter/"


def literal_defaults() -> list[str]:
    bad = []
    for path in sorted(ROLES.glob("*/defaults/*.yml")):
        data = yaml.safe_load(path.read_text()) or {}
        if not isinstance(data, dict):
            continue
        for key, value in data.items():
            if key == SHARED or not isinstance(value, str):
                continue
            if LITERAL in value and SHARED not in value:
                bad.append(f"{path.relative_to(ROOT)}: {key}: {value}")
    return bad


def static_unit_paths() -> list[str]:
    bad = []
    for path in sorted(ROLES.glob("*/files/*.service")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if line.startswith("ReadWritePaths=") and LITERAL in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {line}")
    return bad


def _comment(line: str) -> bool:
    return line.lstrip().startswith(("#", "//", ";", "{#"))


def literal_script_paths() -> list[str]:
    bad = []
    for path in sorted(ROLES.glob("*/templates/**/*")) + sorted(ROLES.glob("*/files/**/*")):
        if not path.is_file() or path.suffix in {".md", ".png", ".svg"}:
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if LITERAL not in line or _comment(line):
                continue
            if "{{" in line or re.search(r"\$\{[A-Za-z_][A-Za-z0-9_]*:-", line):
                continue
            bad.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    return bad


def main() -> int:
    failures = 0
    for name, found in (
        ("role default with a literal textfile path", literal_defaults()),
        ("static unit with a literal textfile path", static_unit_paths()),
        ("template or file with a literal textfile path", literal_script_paths()),
    ):
        for item in found:
            print(f"FAIL {name}: {item}")
            failures += 1
    if failures:
        print(f"{failures} failure(s): default the path to {{{{ {SHARED} | default(...) }}}}")
        return 1
    print("PASS every textfile writer default follows node_exporter_textfile_host_dir")
    return 0


if __name__ == "__main__":
    sys.exit(main())
