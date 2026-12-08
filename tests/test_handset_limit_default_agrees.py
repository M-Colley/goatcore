# SPDX-License-Identifier: Apache-2.0
"""The default `netbird.handset_limit` is one number everywhere it is stated.

ADR 1175: the goat CLI's DEFAULT_HANDSET_LIMIT (crates/goat-cli/src/cmd/admin.rs),
the `handset_limit` description in both copies of operator-manifest.schema.json,
and the console intake form's question default and defaults block. A manifest
that omits the field gets the same number of handset keys whichever path mints
it.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADMIN_RS = ROOT / "crates/goat-cli/src/cmd/admin.rs"
SCHEMAS = [
    ROOT / "ops/operators/schema/operator-manifest.schema.json",
    ROOT / "ops/goat-id-console/internal/onboardlint/operator-manifest.schema.json",
]
FORM = ROOT / "ops/goat-id-console/web/static/admin/onboard-intake-form.json"


def cli_default() -> int:
    m = re.search(r"^const DEFAULT_HANDSET_LIMIT: u32 = (\d+);", ADMIN_RS.read_text(), re.M)
    assert m, f"{ADMIN_RS}: no DEFAULT_HANDSET_LIMIT"
    return int(m.group(1))


def find_key(node, key):
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            found = find_key(v, key)
            if found is not None:
                return found
    return None


def schema_default(path: Path) -> int:
    prop = find_key(json.loads(path.read_text()), "handset_limit")
    assert prop, f"{path}: no handset_limit property"
    m = re.search(r"Default (\d+) when omitted", prop["description"])
    assert m, f"{path}: handset_limit description states no default: {prop['description']!r}"
    return int(m.group(1))


def form_defaults() -> tuple[int, int]:
    form = json.loads(FORM.read_text())
    question = [
        f for s in form["sections"] for f in s.get("fields", []) if f.get("path") == "netbird.handset_limit"
    ]
    assert len(question) == 1, f"{FORM}: {len(question)} handset_limit questions"
    return question[0]["default"], form["defaults"]["netbird.handset_limit"]


def test_every_stated_default_equals_the_cli_default():
    want = cli_default()
    got = {str(p.relative_to(ROOT)): schema_default(p) for p in SCHEMAS}
    asked, filled = form_defaults()
    got[f"{FORM.relative_to(ROOT)} question"] = asked
    got[f"{FORM.relative_to(ROOT)} defaults"] = filled
    wrong = {k: v for k, v in got.items() if v != want}
    assert not wrong, f"DEFAULT_HANDSET_LIMIT is {want}; these state another default: {wrong}"
