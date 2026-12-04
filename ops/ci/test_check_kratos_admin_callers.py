"""check-kratos-admin-callers.py: the real tree passes; a caller with no
entry, a new call in a listed file, a stale entry and an entry without an
owner check each fail.

Run: `python3 -m pytest -q ops/ci/test_check_kratos_admin_callers.py`.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CHECK = HERE / "check-kratos-admin-callers.py"
ALLOW = HERE / "kratos-admin-callers.yaml"


def run(*args):
    return subprocess.run([sys.executable, str(CHECK), *args], capture_output=True, text=True)


def tree(tmp_path, files, entries):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    allow = tmp_path / "allow.yaml"
    allow.write_text(yaml.safe_dump({"callers": entries}))
    return run("--root", str(tmp_path), "--allow", str(allow))


MINT = 'curl -X POST "$KRATOS/admin/recovery/code" -d "$body"\n'
ENTRY = {"path": "ops/x/mint.sh", "count": 1, "check": "created here; the store stamps the owner"}


def test_real_tree_passes():
    r = run()
    assert r.returncode == 0, r.stderr
    assert "each listed with its owner check" in r.stdout


def test_every_entry_names_a_check():
    for e in yaml.safe_load(ALLOW.read_text())["callers"]:
        assert str(e["check"]).strip(), e["path"]


def test_planted_caller_fails(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": MINT, "ops/x/new.py": 'u = f"{a}/admin/identities/{i}"\n'}, [ENTRY])
    assert r.returncode == 1
    assert "ops/x/new.py: calls the Kratos admin API" in r.stderr


def test_planted_go_client_call_fails(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": MINT, "ops/x/h.go": "rl, err := cli.MintRecoveryLink(ctx, id)\n"}, [ENTRY])
    assert r.returncode == 1 and "ops/x/h.go" in r.stderr


def test_new_call_in_listed_file_fails(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": MINT * 2}, [ENTRY])
    assert r.returncode == 1 and "2 matching lines, the entry says 1" in r.stderr


def test_stale_entry_fails(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": "echo nothing\n"}, [ENTRY])
    assert r.returncode == 1 and "no longer calls" in r.stderr


def test_entry_without_check_fails(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": MINT}, [dict(ENTRY, check="")])
    assert r.returncode == 1 and "names no owner check" in r.stderr


def test_listed_tree_passes_and_tests_are_skipped(tmp_path):
    r = tree(tmp_path, {"ops/x/mint.sh": MINT, "ops/x/h_test.go": "cli.MintRecoveryLink(ctx, id)\n",
                        "tests/t.sh": MINT}, [ENTRY])
    assert r.returncode == 0, r.stderr
