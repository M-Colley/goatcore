#!/usr/bin/env bats

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"

setup() {
  export RUNNER_TEMP="$BATS_TEST_TMPDIR"
  export GITHUB_OUTPUT="$BATS_TEST_TMPDIR/job-output"
  export ACL_FIXTURE_PATHS="$BATS_TEST_TMPDIR/changed-paths"
  export ACL_GIT_FAILURE=0
  # The selection tests everything on a run started by hand; a test that wants
  # another event sets it, so the runner's own event does not decide the result.
  export GITHUB_EVENT_NAME=pull_request
  mkdir -p "$BATS_TEST_TMPDIR/bin"

  python3 - "$REPO_ROOT/.github/workflows/acl-assertions.yml" \
    "$BATS_TEST_TMPDIR/select-inputs.sh" <<'PY'
import sys
from pathlib import Path
import yaml

doc = yaml.safe_load(Path(sys.argv[1]).read_text())
Path(sys.argv[2]).write_text(doc["jobs"]["assertions"]["steps"][1]["run"])
PY

  cat > "$BATS_TEST_TMPDIR/bin/git" <<'SH'
#!/usr/bin/env bash
if [ "$ACL_GIT_FAILURE" -ne 0 ]; then
  exit "$ACL_GIT_FAILURE"
fi
cat "$ACL_FIXTURE_PATHS"
SH
  chmod +x "$BATS_TEST_TMPDIR/bin/git"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"
}

@test "ACL workflow reports on every PR and limits Rust to its inputs" {
  python3 - "$REPO_ROOT/.github/workflows/acl-assertions.yml" <<'PY'
import sys
from pathlib import Path
import yaml

doc = yaml.safe_load(Path(sys.argv[1]).read_text())
events = doc.get("on", doc.get(True))
assert events["pull_request"] is None
job = doc["jobs"]["assertions"]
assert "if" not in job
assert job["steps"][0]["with"]["fetch-depth"] >= 2
assert job["steps"][1]["shell"] == "bash"
for step in job["steps"][2:]:
    assert step["if"].startswith("steps.changes.outputs.run_tests == 'true'"), step
assert any(step.get("run") == "cargo test --locked -p panoscope-core" for step in job["steps"])
# The cargo cache is restored everywhere and saved from main only.
uses = [step.get("uses", "") for step in job["steps"]]
assert not any(u.startswith("actions/cache@") for u in uses), uses
saves = [step for step in job["steps"] if step.get("uses", "").startswith("actions/cache/save@")]
assert len(saves) == 1 and "github.ref == 'refs/heads/main'" in saves[0]["if"], saves
assert events["push"]["branches"] == ["main"]
assert ".github/workflows/acl-assertions.yml" in events["push"]["paths"]
PY

  local path
  for path in ops/ansible/netbird_acl_matrix.yml ops/ansible/netbird_acl_taxonomy.yml \
    crates/panoscope-core/src/aclcheck.rs crates/Cargo.toml crates/Cargo.lock \
    .github/workflows/acl-assertions.yml; do
    printf '%s\0' "$path" > "$ACL_FIXTURE_PATHS"
    : > "$GITHUB_OUTPUT"
    run bash -e -o pipefail "$BATS_TEST_TMPDIR/select-inputs.sh"
    [ "$status" -eq 0 ]
    grep -qx 'run_tests=true' "$GITHUB_OUTPUT"
  done
}

@test "a run started by hand runs the tests whatever changed" {
  printf '%s\0' docs/example.md > "$ACL_FIXTURE_PATHS"
  GITHUB_EVENT_NAME=workflow_dispatch run bash -e -o pipefail "$BATS_TEST_TMPDIR/select-inputs.sh"
  [ "$status" -eq 0 ]
  grep -qx 'run_tests=true' "$GITHUB_OUTPUT"
}

@test "unrelated files leave the ACL check successful without a Rust build" {
  printf '%s\0' docs/example.md crates/goat-cli/src/cmd/topics.rs \
    $'docs/quoted-\n"name.md' > "$ACL_FIXTURE_PATHS"
  run bash -e -o pipefail "$BATS_TEST_TMPDIR/select-inputs.sh"
  [ "$status" -eq 0 ]
  grep -qx 'run_tests=false' "$GITHUB_OUTPUT"
}

@test "a failed Git diff fails the ACL check before it can skip Rust" {
  : > "$ACL_FIXTURE_PATHS"
  export ACL_GIT_FAILURE=128
  run bash -e -o pipefail "$BATS_TEST_TMPDIR/select-inputs.sh"
  [ "$status" -eq 128 ]
  [ ! -s "$GITHUB_OUTPUT" ]
}
