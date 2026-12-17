#!/usr/bin/env bats
#
# The release drivers deploy what main pins. When main does not pin the ref that
# was asked for, fastlane.sh and rc.sh stop before any deploy and say so, even if
# the landing step returned success.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
DIGEST=sha256:2222222222222222222222222222222222222222222222222222222222222222
OLD="ghcr.io/{{ ghcr_org }}/widget:sha-0000000@sha256:1111111111111111111111111111111111111111111111111111111111111111"
NEW="ghcr.io/{{ ghcr_org }}/widget:sha-b7a1621@$DIGEST"

setup() {
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  FIXTURE="$BATS_TEST_TMPDIR/repo"
  export DEPLOYS="$BATS_TEST_TMPDIR/deploys"
  : > "$DEPLOYS"
}

# --- fastlane.sh, whole, on a fixture repository whose tools are stubs ----------

# The least a real fastlane run needs. Its pr-land.sh commits the change on the
# branch and returns success; with LAND_ON_MAIN=1 it also puts it on origin/main.
fastlane_fixture() {
  mkdir -p "$FIXTURE/ops/pins" "$FIXTURE/ops/release" "$FIXTURE/ops/scripts" "$FIXTURE/ops/goatbuilder" \
    "$FIXTURE/ops/ansible/roles/widget" "$BATS_TEST_TMPDIR/bin"
  printf 'repo:\n  source: example-org/demo\n' > "$FIXTURE/ops/goatbuilder/goatbuilder.yaml"
  cat > "$FIXTURE/ops/pins/fleet-pins.yaml" <<YAML
components:
  widget:
    var: widget_image
    image_workflow: .github/workflows/widget-image.yml
    fleet: "$OLD"
goatnets:
  zagros:
    members: [zagros]
YAML
  printf '%s\n' 'hosts: "{{ target }}"' 'tasks: []' > "$FIXTURE/ops/ansible/widget-deploy.yml"
  : > "$FIXTURE/ops/ansible/roles/widget/keep"
  echo 'print("pins ok")' > "$FIXTURE/ops/pins/generate-pins.py"
  printf 'if __name__ == "__main__":\n    print("hotfix record written: none")\n' > "$FIXTURE/ops/release/graduate.py"
  cat > "$FIXTURE/ops/scripts/pr-land.sh" <<'SH'
#!/bin/bash
set -e
git commit -q -a -m landed
if [ "${LAND_ON_MAIN:-0}" = 1 ]; then git push -q origin HEAD:main; fi
SH
  printf '#!/bin/bash\necho "$*" >> "$DEPLOYS"\n' > "$FIXTURE/ops/scripts/deploy-component.sh"
  printf '#!/bin/sh\necho %s\n' "$DIGEST" > "$BATS_TEST_TMPDIR/bin/gh"
  chmod +x "$FIXTURE/ops/scripts/pr-land.sh" "$FIXTURE/ops/scripts/deploy-component.sh" "$BATS_TEST_TMPDIR/bin/gh"
  git init -q --bare -b main "$BATS_TEST_TMPDIR/origin.git"
  git init -q -b main "$FIXTURE"
  git -C "$FIXTURE" add -A
  git -C "$FIXTURE" commit -q -m fixture
  git -C "$FIXTURE" remote add origin "$BATS_TEST_TMPDIR/origin.git"
  git -C "$FIXTURE" push -q origin main
}

fastlane() {
  cd "$FIXTURE" || return
  run env PATH="$BATS_TEST_TMPDIR/bin:$PATH" bash "$REPO_ROOT/ops/scripts/fastlane.sh" widget \
    --ref sha-b7a1621 --reason "pin on main test" --ack "Bats Suite"
  echo "status $status: $output"   # bats prints this only when an assertion below fails
}

@test "fastlane: main still pins the old ref after the landing: stops, deploys nothing" {
  fastlane_fixture
  fastlane
  [ "$status" -ne 0 ]
  [[ "$output" == *"main pins widget at $OLD, not $NEW"* ]]
  [[ "$output" == *"nothing was deployed"* ]]
  [ ! -s "$DEPLOYS" ]
}

@test "fastlane: main pins the requested ref: deploys" {
  fastlane_fixture
  export LAND_ON_MAIN=1
  fastlane
  [ "$status" -eq 0 ]
  [ "$(cat "$DEPLOYS")" = "widget --goatnet zagros" ]
}

# --- rc.sh's check, as rc.sh defines it -----------------------------------------

require() { # $1 goatnet, $2 DRY: the refusal's text and status
  sed -n '/^require_pin() {/,/^}/p' "$REPO_ROOT/ops/scripts/rc.sh" > "$BATS_TEST_TMPDIR/fn.sh"
  [ -s "$BATS_TEST_TMPDIR/fn.sh" ] || { echo "rc.sh defines no require_pin"; return 99; }
  cat > "$BATS_TEST_TMPDIR/pins.yaml" <<YAML
components:
  widget:
    fleet: "$OLD"
    deviations:
      zagros_dev:
        value: "$NEW"
YAML
  # shellcheck disable=SC2016 # expanded by the inner shell
  DRY="$2" PINS="$BATS_TEST_TMPDIR/pins.yaml" COMP=widget REF="$NEW" run bash -c \
    'die() { echo "rc: $*" >&2; exit 1; }; . "$1"; require_pin "$2"; echo deploys' _ "$BATS_TEST_TMPDIR/fn.sh" "$1"
  echo "status $status: $output"
}

@test "rc: a goatnet whose deviation is the candidate is deployed" {
  require zagros_dev 0
  [ "$status" -eq 0 ]
  [ "$output" = deploys ]
}

@test "rc: a goatnet main still pins at another ref is refused" {
  require zagros 0
  [ "$status" -eq 1 ]
  [[ "$output" == *"main pins widget on zagros at $OLD, not $NEW"* ]]
}

@test "rc: a dry run lands nothing and is not refused" {
  require zagros 1
  [ "$status" -eq 0 ]
}

@test "rc: each deploy that installs the candidate follows the check for the same goatnet" {
  local g
  for g in DEV PRE PROD; do
    grep -A1 "require_pin \"\$$g\"" "$REPO_ROOT/ops/scripts/rc.sh" \
      | grep -q "deploy-component.sh\" \"\$COMP\" --goatnet \"\$$g\"\$" || { echo "no check before the $g deploy"; return 1; }
  done
}

# --- rc.sh's landing, as rc.sh defines it ----------------------------------------

@test "rc: a re-run whose pin already merged brings the deploy checkout to main" {
  # An earlier run stopped while its pull request was queued; the queue merged it
  # since. The worktree is at that main, the checkout the deploy reads is not.
  git init -q --bare -b main "$BATS_TEST_TMPDIR/origin.git"
  git init -q -b main "$FIXTURE"
  git -C "$FIXTURE" remote add origin "$BATS_TEST_TMPDIR/origin.git"
  echo old > "$FIXTURE/pin"
  git -C "$FIXTURE" add pin
  git -C "$FIXTURE" commit -q -m old
  git -C "$FIXTURE" push -q origin main
  git -C "$FIXTURE" worktree add -q "$BATS_TEST_TMPDIR/wt" -b chore/rc
  echo new > "$BATS_TEST_TMPDIR/wt/pin"
  git -C "$BATS_TEST_TMPDIR/wt" commit -q -a -m new
  git -C "$BATS_TEST_TMPDIR/wt" push -q origin HEAD:main
  [ "$(cat "$FIXTURE/pin")" = old ]
  sed -n -e '/^repo_to_main() {/,/^}/p' -e '/^land() {/,/^}/p' "$REPO_ROOT/ops/scripts/rc.sh" > "$BATS_TEST_TMPDIR/fn.sh"
  # shellcheck disable=SC2016 # expanded by the inner shell
  ASSEMBLED=0 DRY=0 REPO="$FIXTURE" WT="$BATS_TEST_TMPDIR/wt" run bash -c \
    'set -euo pipefail; note() { echo "$*"; }; die() { echo "rc: $*" >&2; exit 1; }; . "$1"; land title body' _ "$BATS_TEST_TMPDIR/fn.sh"
  echo "status $status: $output"
  [ "$status" -eq 0 ]
  [[ "$output" == *"nothing to land"* ]]
  [ "$(cat "$FIXTURE/pin")" = new ]
}
