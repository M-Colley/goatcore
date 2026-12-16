"""deployed-digest-scan.py scans what the goatnets run, once per digest, and never blocks.

Runs against fixtures/deployed-digest-scan/survey.json, a survey in the shape
`goatbuilder survey --all -o json` writes, with a fake `trivy` on PATH:

  - zagros-dev: a ledger row and a container at the same digest (one image);
    a ref with a registry port; a release tag and an empty ledger cell (not
    images); a container at a digest no ledger names (drift) and a stopped one;
  - zagros-prod: the dev portal digest again (scanned once for both), and a
    digest the fake Trivy fails on;
  - zagros-lab: a goatnet whose read failed, which is not scanned, not clean.
"""

import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "deployed-digest-scan.py"
_SURVEY = pathlib.Path(__file__).resolve().parent / "fixtures" / "deployed-digest-scan" / "survey.json"
_SPEC = importlib.util.spec_from_file_location("deployed_digest_scan", _SCRIPT)
dds = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dds)

A, B, C, D, E = ("sha256:" + ch * 64 for ch in "abcde")

FAKE_TRIVY = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_TRIVY_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
if args[:1] == ["version"]:
    print(json.dumps({"Version": "0.0.0-fake", "VulnerabilityDB": {"UpdatedAt": os.environ["FAKE_TRIVY_DB"]}}))
    sys.exit(0)
ref = args[-1]
out = args[args.index("--output") + 1]
if os.environ.get("FAKE_TRIVY_FAIL", "-") in ref:
    print("FATAL\tFatal error\trun error: image scan error: context deadline exceeded")
    sys.exit(1)
if os.environ.get("FAKE_TRIVY_UNAUTHORIZED", "-") in ref:
    print("\t* remote error: GET https://registry.example.org/v2/goat/x/manifests/y: UNAUTHORIZED: authentication required")
    sys.exit(1)
if os.environ.get("FAKE_TRIVY_UNPULLABLE", "-") in ref:
    print("\t* remote error: GET https://registry.example.org/v2/goat/x/manifests/y: MANIFEST_UNKNOWN: manifest unknown")
    sys.exit(1)
vulns = [
    {"VulnerabilityID": "CVE-2099-0001", "PkgName": "libfixture", "InstalledVersion": "1.0",
     "FixedVersion": "1.1", "Severity": "CRITICAL", "Title": "fixture"},
    {"VulnerabilityID": "CVE-2099-0002", "PkgName": "libfixture", "InstalledVersion": "1.0",
     "FixedVersion": "", "Severity": "HIGH", "Title": "fixture"},
]
with open(out, "w") as f:
    json.dump({"Results": [{"Target": ref, "Vulnerabilities": vulns}]}, f)
'''


def run(tmp, *extra, survey=_SURVEY, db="2026-12-16T00:00:00.123456789Z", fail=E, unpullable="-", unauthorized="-"):
    tmp = pathlib.Path(tmp)
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    trivy = bin_dir / "trivy"
    trivy.write_text(FAKE_TRIVY, encoding="utf-8")
    trivy.chmod(trivy.stat().st_mode | stat.S_IXUSR)
    env = dict(
        os.environ,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_TRIVY_LOG=str(tmp / "trivy.log"),
        FAKE_TRIVY_DB=db,
        FAKE_TRIVY_FAIL=fail,
        FAKE_TRIVY_UNPULLABLE=unpullable,
        FAKE_TRIVY_UNAUTHORIZED=unauthorized,
    )
    out_root = tmp / "out"
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT), "--survey", str(survey), "--out-root", str(out_root), *extra],
        env=env, text=True, capture_output=True,
    )
    runs = sorted(out_root.iterdir()) if out_root.is_dir() else []
    report = json.loads((runs[-1] / "report.json").read_text()) if runs else None
    log = (tmp / "trivy.log").read_text().splitlines() if (tmp / "trivy.log").exists() else []
    return proc, report, log, (runs[-1] if runs else None)


def images(report, goatnet):
    g = next(g for g in report["goatnets"] if g["goatnet"] == goatnet)
    return {i["digest"]: i for i in g["images"]}


def test_scan_ref_drops_the_tag_and_keeps_a_registry_port():
    assert dds.scan_ref(f"r.example.org/goat/portal:v1@{A}") == (A, f"r.example.org/goat/portal@{A}")
    assert dds.scan_ref(f"r.example.org:5000/goat/relay@{B}") == (B, f"r.example.org:5000/goat/relay@{B}")
    assert dds.scan_ref("v1.2.3") is None
    assert dds.scan_ref("") is None
    assert dds.scan_ref("r.example.org/goat/x@sha256:short") is None


def test_ledger_and_containers_are_one_set_per_goatnet():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp, fail="-")
        assert proc.returncode == 0, proc.stderr
        dev = images(report, "zagros-dev")
        assert set(dev) == {A, B, C, D}, sorted(dev)
        assert dev[A]["sources"] == ["container", "ledger"]
        assert dev[A]["components"] == ["portal"]
        assert dev[A]["host_count"] == 1
        assert dev[B]["ref"] == f"registry.example.org:5000/goat/relay@{B}"
        assert dev[C]["sources"] == ["container"]  # drift: no ledger row names it
        assert dev[D]["components"] == ["old-sidecar"]  # stopped containers count


def test_a_digest_on_two_goatnets_is_scanned_once():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, log, _ = run(tmp, fail="-")
        scans = [line for line in log if line.startswith("image ")]
        assert len(scans) == 5, scans
        assert sum(A in line for line in scans) == 1
        assert images(report, "zagros-prod")[A]["status"] == "scanned"
        assert images(report, "zagros-dev")[A]["status"] == "scanned"


def test_an_unread_goatnet_is_not_scanned_never_clean():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp, fail="-")
        lab = next(g for g in report["goatnets"] if g["goatnet"] == "zagros-lab")
        assert lab["status"] == "not scanned"
        assert lab["error"] and lab["images"] == []
        assert "2 goatnet(s) scanned, 1 not scanned" in proc.stdout


def test_findings_exit_0_and_count_fixable():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, run_dir = run(tmp, fail="-")
        assert proc.returncode == 0, proc.stderr
        assert images(report, "zagros-dev")[A]["fixable"] == {"CRITICAL": 1, "HIGH": 0}
        assert "critical 5 (5 fixable), high 5 (0 fixable)" in proc.stdout, proc.stdout
        assert (run_dir / "report.html").is_file()
        assert stat.S_IMODE(run_dir.stat().st_mode) == 0o700


def test_a_scan_error_exits_1_and_is_named():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp)
        assert proc.returncode == 1, proc.stdout
        assert images(report, "zagros-prod")[E]["status"] == "error"
        assert "an error is not a clean scan" in proc.stderr


def test_an_unpullable_digest_is_a_warning_not_a_failure():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp, fail="-", unpullable=D)
        assert proc.returncode == 0, proc.stderr
        assert images(report, "zagros-dev")[D]["status"] == "not pullable"
        assert "1 not pullable" in proc.stdout
        assert report["no_digest_pulled"] is False


def test_a_refused_credential_is_its_own_result_and_exits_1():
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp, fail="-", unauthorized=C)
        assert proc.returncode == 1, proc.stdout
        assert images(report, "zagros-dev")[C]["status"] == "credential error"
        assert "1 credential error, 0 error" in proc.stdout, proc.stdout
        assert "refused the credential" in proc.stderr


def test_no_digest_pulled_exits_1_not_clean():
    # An expired credential that the registry answers with "denied" makes
    # every digest look unpublished; all of them at once is not a clean run.
    with tempfile.TemporaryDirectory() as tmp:
        proc, report, _log, _ = run(tmp, fail="-", unpullable="registry.example.org")
        assert proc.returncode == 1, proc.stdout
        assert report["no_digest_pulled"] is True
        assert "5 not pullable" in proc.stdout and "NO DIGEST PULLED" in proc.stdout
        assert "check the registry credential" in proc.stderr


def test_an_old_db_is_marked_stale():
    with tempfile.TemporaryDirectory() as tmp:
        _proc, report, _log, _ = run(tmp, fail="-", db="2026-01-01T00:00:00Z")
        assert report["trivy_db"]["stale"] is True
    with tempfile.TemporaryDirectory() as tmp:
        _proc, report, _log, _ = run(tmp, fail="-", db="not a time")
        assert report["trivy_db"]["stale"] is True and report["trivy_db"]["age_hours"] is None


def test_skip_db_update_reaches_trivy():
    with tempfile.TemporaryDirectory() as tmp:
        _proc, _report, log, _ = run(tmp, "--skip-db-update", fail="-")
        assert all("--skip-db-update" in line for line in log if line.startswith("image "))


def test_no_goatnet_read_exits_2():
    with tempfile.TemporaryDirectory() as tmp:
        survey = json.loads(_SURVEY.read_text())
        survey["goatnets"] = [g for g in survey["goatnets"] if g["error"]]
        path = pathlib.Path(tmp) / "survey.json"
        path.write_text(json.dumps(survey))
        proc, report, log, _ = run(tmp, survey=path)
        assert proc.returncode == 2 and report is None
        assert not any(line.startswith("image ") for line in log)


def test_the_summary_line_names_no_goatnet():
    with tempfile.TemporaryDirectory() as tmp:
        proc, _report, _log, _ = run(tmp, fail="-")
        assert "zagros" not in proc.stdout


if __name__ == "__main__":
    # Standalone, so the Trivy workflow can run it without installing pytest.
    cases = [fn for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    for case in cases:
        case()
    print(f"ok: deployed digest scan, {len(cases)} cases")
