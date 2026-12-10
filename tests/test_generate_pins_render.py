# SPDX-License-Identifier: Apache-2.0
"""ops/pins/generate-pins.py renders each member group's pins.yml from the pin
table. These tests drive render() and wrap_comment() on a synthetic table
(goatnet zagros with two member groups, one single-member goatnet), and the
--check and --goatnet paths on the committed tree."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/pins/generate-pins.py"
spec = importlib.util.spec_from_file_location("generate_pins", SCRIPT)
gp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gp)

APP_FLEET = "ghcr.io/example/app@sha256:" + "a" * 64
APP_CANARY = "ghcr.io/example/app@sha256:" + "b" * 64


def table():
    goatnets = {"zagros": {"members": ["zagros_a", "zagros_b"]}, "solo": {"members": ["solo_a"]}}
    components = {
        "app": {"var": "app_image", "fleet": APP_FLEET, "note": "The app every member runs.",
                "deviations": {"zagros_b": {"value": APP_CANARY, "reason": "canary for the new build",
                                            "until": "2027-01-31"}}},
        "gone": {"var": "gone_image", "fleet": "ghcr.io/example/gone:1",
                 "deviations": {"solo": {"absent": True, "reason": "this goatnet has no gone"}}},
        "watched": {"var": "watched_image", "fleet": "ghcr.io/example/watched:1",
                    "render_watch": ["/etc/watched/a.conf", "/etc/watched/b.conf"],
                    "ledger_component": "watched-ledger"},
        "optin": {"var": "optin_image", "fleet": "ghcr.io/example/optin:1", "opt_in": True,
                  "_opted_in": ["solo"]},
    }
    return goatnets, components


def body(text):
    """The lines after the fixed header: the part render() decides."""
    lines = text.splitlines()
    return lines[lines.index("# --- consistency: which generation governs this node (CF-3) ---"):]


def test_a_member_renders_the_fleet_value_and_its_governing_goatnet():
    goatnets, components = table()
    out = gp.render("zagros_a", "zagros", goatnets, components)
    assert body(out) == [
        "# --- consistency: which generation governs this node (CF-3) ---",
        'consistency_goatnet: "zagros"',
        'consistency_member_group: "zagros_a"',
        "",
        "# --- consistency: declared config render watch-sets (CF-4) ---",
        "# Consumed by rollback-ledger/tasks/render-manifest.yml (default-off:",
        "# consistency_render_manifest_enabled). Declared in fleet-pins.yaml;",
        "# see docs/design/consistency-foundation.md §5.2a.",
        "consistency_render_watch:",
        '  "watched-ledger":',
        '    - "/etc/watched/a.conf"',
        '    - "/etc/watched/b.conf"',
        "",
        "# app",
        "# The app every member runs.",
        'app_image: "%s"' % APP_FLEET,
        "",
        "# gone",
        'gone_image: "ghcr.io/example/gone:1"',
        "",
        "# watched",
        'watched_image: "ghcr.io/example/watched:1"',
    ]
    assert out.endswith('"\n') and not out.endswith("\n\n")


def test_the_header_names_the_member_its_goatnet_and_its_peers():
    goatnets, components = table()
    out = gp.render("zagros_a", "zagros", goatnets, components)
    assert out.startswith("---\n# zagros_a image pins. GENERATED FILE")
    assert "governed `*_image` / release-tag pin of the `zagros` goatnet" in out
    assert "zagros_a and zagros_b render from the same table row" in " ".join(
        l.lstrip("# ") for l in out.splitlines())
    solo = gp.render("solo_a", "solo", goatnets, components)
    assert "goatnet has one member today" in " ".join(l.lstrip("# ") for l in solo.splitlines())


def test_a_member_deviation_renders_its_value_reason_and_end():
    goatnets, components = table()
    lines = body(gp.render("zagros_b", "zagros", goatnets, components))
    i = lines.index("# app")
    assert lines[i:i + 5] == [
        "# app",
        "# DEVIATION from the fleet value. Reason: canary for the new build",
        "# until: 2027-01-31",
        "# The app every member runs.",
        'app_image: "%s"' % APP_CANARY,
    ]


def test_an_absent_component_is_a_comment_with_its_reason_and_no_pin():
    goatnets, components = table()
    lines = body(gp.render("solo_a", "solo", goatnets, components))
    i = lines.index("# gone — NOT DEPLOYED here (declared `absent` in fleet-pins.yaml).")
    assert lines[i + 1:i + 3] == ["# Reason: this goatnet has no gone", ""]
    assert not any(l.startswith("gone_image:") for l in lines)


def test_an_opt_in_component_renders_only_where_the_goatnet_opted_in():
    goatnets, components = table()
    assert "optin_image" not in gp.render("zagros_a", "zagros", goatnets, components)
    assert 'optin_image: "ghcr.io/example/optin:1"' in gp.render("solo_a", "solo", goatnets, components)


def test_no_watch_block_when_the_watched_component_is_absent_for_the_member():
    goatnets, components = table()
    components["watched"]["deviations"] = {"solo": {"absent": True, "reason": "none here"}}
    assert "consistency_render_watch" not in gp.render("solo_a", "solo", goatnets, components)
    assert '  "watched-ledger":' in gp.render("zagros_a", "zagros", goatnets, components)


def test_the_watch_key_falls_back_to_the_component_name():
    goatnets, components = table()
    del components["watched"]["ledger_component"]
    assert '  "watched":' in gp.render("zagros_a", "zagros", goatnets, components)


def test_a_component_another_typed_group_carries_is_not_named():
    goatnets, components = table()
    placement = [("zagros_a", {"app"})]
    lines = body(gp.render("zagros_a", "zagros", goatnets, components, placement))
    assert "# app" in lines
    assert not any(l.startswith(("gone_image:", "watched_image:", "consistency_render_watch")) for l in lines)


def test_wrap_comment_breaks_at_the_width_and_keeps_every_word():
    text = "one two three four five six seven eight nine ten eleven twelve"
    lines = gp.wrap_comment(text, width=20)
    assert lines == ["# one two three", "# four five six", "# seven eight nine", "# ten eleven twelve"]
    assert all(len(l) <= 20 for l in lines)
    assert gp.wrap_comment("") == []
    assert gp.wrap_comment("word", indent="## ") == ["## word"]


def test_wrap_comment_keeps_a_word_longer_than_the_width_on_its_own_line():
    assert gp.wrap_comment("a " + "x" * 30 + " b", width=10) == ["# a", "# " + "x" * 30, "# b"]


def run_script(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True)


def test_check_of_a_tree_with_no_goatnet_is_a_schema_error():
    # This repository declares no goatnet (a deployment's overlay does): --check
    # stops at the table with exit 2 rather than reporting a pass over nothing.
    r = run_script("--check")
    assert r.returncode == 2, r.stdout + r.stderr
    assert r.stderr == "ERROR: fleet-pins.yaml + lite-pins.yaml: no goatnet is declared in either table\n"


def test_check_of_one_goatnet_prints_one_fail_line_per_reason():
    r = run_script("--check", "--goatnet", "zagros")
    assert r.returncode == 1
    assert r.stdout == "FAIL: fleet-pins.yaml + lite-pins.yaml: no goatnet is declared in either table\n"


def test_goatnet_without_check_is_a_usage_error():
    r = run_script("--goatnet", "zagros")
    assert r.returncode == 2
    assert "--goatnet is for --check" in r.stderr
