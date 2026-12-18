# SPDX-License-Identifier: Apache-2.0
"""validate-partners.py names a wire key granted outward to two partners: each
partner then receives that set once per republisher, at the sum of both lanes'
rates (ops/federation/republisher/README.md, "Two peerings on one core")."""
import os
import subprocess
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VALIDATOR = os.path.join(ROOT, "ops", "federation", "validate-partners.py")


def declaration(sid, egress):
    return textwrap.dedent("""\
        sovereign_id: {sid}
        level: exchanging
        partner_cn: fed.{sid}.xaa.01
        ingress:
          - "from/{sid}/**"
        egress:
        {egress}
        rationale: >-
          Synthetic declaration for the validator's shared-set test. Not a peering.
    """).format(sid=sid, egress="\n".join('  - "%s"' % k for k in egress))


def run(tmp_path, files):
    d = tmp_path / "partners"
    d.mkdir()
    for name, text in files.items():
        (d / name).write_text(text)
    return subprocess.run([sys.executable, VALIDATOR, "--partners", str(d)],
                          capture_output=True, text=True)


def test_two_partners_granted_one_set_are_named_and_still_pass(tmp_path):
    r = run(tmp_path, {"xab.yaml": declaration("xab", ["from/xaa/weather/**", "from/xaa/tracks/**"]),
                       "xac.yaml": declaration("xac", ["from/xaa/weather/**"])})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "xab.yaml and xac.yaml: both are granted 'from/xaa/weather/**' outward" in r.stdout, r.stdout
    assert "tracks" not in r.stdout.split("[federation-partners] note")[1], r.stdout
    assert "[federation-partners] PASS" in r.stdout


def test_a_wider_grant_that_holds_another_partners_set_is_named(tmp_path):
    r = run(tmp_path, {"xab.yaml": declaration("xab", ["from/xaa/**"]),
                       "xac.yaml": declaration("xac", ["from/xaa/weather/**"])})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "both are granted 'from/xaa/weather/**' outward" in r.stdout, r.stdout


def test_partners_granted_different_sets_get_no_note(tmp_path):
    r = run(tmp_path, {"xab.yaml": declaration("xab", ["from/xaa/weather/**"]),
                       "xac.yaml": declaration("xac", ["from/xaa/weatherstation/**", "from/xaa/tracks/**"])})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "both are granted" not in r.stdout, r.stdout


def test_an_example_file_is_not_compared(tmp_path):
    r = run(tmp_path, {"EXAMPLE-xab.yaml": declaration("xab", ["from/xaa/weather/**"]),
                       "xac.yaml": declaration("xac", ["from/xaa/weather/**"])})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "both are granted" not in r.stdout, r.stdout
