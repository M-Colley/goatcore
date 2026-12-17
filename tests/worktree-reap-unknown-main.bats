#!/usr/bin/env bats
#
# worktree-reap.sh removes a worktree only when its work is kept elsewhere: merged
# into a remote's main, already pushed, or pushed by the script. A branch it could
# not compare with any remote main is not known to be merged, so it is HOLD and
# --apply leaves it alone. A comparison that fails is not a comparison either.
#
# Each case builds its own repository under BATS_TEST_TMPDIR and runs the real
# script from its main worktree, with a gh that answers nothing: no network, no
# GitHub, nothing outside the test directory.

setup() {
  REAP="$(cd "$BATS_TEST_DIRNAME/.." && pwd)/ops/scripts/worktree-reap.sh"
  BIN="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$BIN"
  printf '#!/bin/sh\nexit 1\n' > "$BIN/gh"
  chmod +x "$BIN/gh"
  export PATH="$BIN:$PATH"
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  MAIN="$BATS_TEST_TMPDIR/demo"
  WT="$BATS_TEST_TMPDIR/demo-wt"
}

# A repository on main with one commit, and a worktree on `feature` with one
# commit of its own that exists nowhere else.
local_feature() {
  git init -q -b main "$MAIN"
  echo one > "$MAIN/a"
  git -C "$MAIN" add a
  git -C "$MAIN" commit -q -m one
  git -C "$MAIN" worktree add -q "$WT" -b feature
  echo two > "$WT/b"
  git -C "$WT" add b
  git -C "$WT" commit -q -m two
}

plan_row() { # the plan line for `feature`
  printf '%s\n' "$output" | awk '$2 == "feature"'
}

@test "no remote: the local-only branch is HOLD, not REAP" {
  local_feature
  cd "$MAIN"
  run bash "$REAP"
  [ "$status" -eq 0 ]
  row="$(plan_row)"
  [[ "$row" == HOLD* ]] || { echo "plan row: $row"; return 1; }
  [[ "$row" != *"fully merged"* ]]
}

@test "no remote: --apply removes neither the worktree nor the branch" {
  local_feature
  cd "$MAIN"
  run bash "$REAP" --apply --yes
  [ "$status" -eq 0 ]
  [ -d "$WT" ]
  git -C "$MAIN" show-ref --verify --quiet refs/heads/feature
}

@test "an empty bare remote: no main to compare with, so HOLD and nothing removed" {
  local_feature
  git init -q --bare "$BATS_TEST_TMPDIR/empty.git"
  git -C "$MAIN" remote add origin "$BATS_TEST_TMPDIR/empty.git"
  cd "$MAIN"
  run bash "$REAP" --apply --yes
  [ "$status" -eq 0 ]
  row="$(plan_row)"
  [[ "$row" == HOLD* ]] || { echo "plan row: $row"; return 1; }
  [ -d "$WT" ]
  git -C "$MAIN" show-ref --verify --quiet refs/heads/feature
}

@test "a comparison that fails is not 'merged': HOLD" {
  local_feature
  git -C "$MAIN" remote add origin "$BATS_TEST_TMPDIR/gone.git"
  # origin/main exists but names a blob, not a commit: show-ref accepts it and
  # git cherry fails on it.
  git -C "$MAIN" update-ref refs/remotes/origin/main "$(git -C "$MAIN" rev-parse HEAD:a)"
  # and the fetch at the top of the script cannot replace it: origin does not exist
  cd "$MAIN"
  run bash "$REAP"
  [ "$status" -eq 0 ]
  row="$(plan_row)"
  [[ "$row" == HOLD* ]] || { echo "plan row: $row"; return 1; }
}

@test "a normal clone: a branch merged into origin/main is still REAP" {
  local_feature
  git init -q --bare "$BATS_TEST_TMPDIR/origin.git"
  git -C "$MAIN" remote add origin "$BATS_TEST_TMPDIR/origin.git"
  git -C "$MAIN" push -q origin feature:main
  cd "$MAIN"
  run bash "$REAP" --apply --yes
  [ "$status" -eq 0 ]
  printf '%s\n' "$output" | command grep -q '^REAPED *feature'
  [ ! -d "$WT" ]
}
