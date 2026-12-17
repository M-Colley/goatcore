#!/usr/bin/env bats
#
# pr-land.sh prints "merged" and exits 0 only when the pull request is merged and
# its merge commit is on the fetched origin/main: the release drivers deploy from
# main on that word. On a main with a merge queue `gh pr merge` returns 0 as soon
# as the pull request is queued, and gh refuses --delete-branch there.
#
# Each case runs the real script on a clone of a bare repository of its own, with
# a stub gh that queues without merging and a sleep that does not wait: no
# network, no GitHub, nothing outside the test directory.

setup() {
  LAND="$(cd "$BATS_TEST_DIRNAME/.." && pwd)/ops/scripts/pr-land.sh"
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  # what the stub gh reads: the bare repository, the state it reports, its log
  export ORIGIN="$BATS_TEST_TMPDIR/example-org/demo.git" GH_DIR="$BATS_TEST_TMPDIR/gh"
  WT="$BATS_TEST_TMPDIR/wt"
  mkdir -p "$GH_DIR" "$BATS_TEST_TMPDIR/bin"
  git init -q --bare -b main "$ORIGIN"
  git clone -q "$ORIGIN" "$WT" 2>/dev/null
  git -C "$WT" checkout -q -b main 2>/dev/null || true
  echo one > "$WT/pin"
  git -C "$WT" add pin
  git -C "$WT" commit -q -m one
  git -C "$WT" push -q origin main
  OLD_MAIN="$(git -C "$ORIGIN" rev-parse --short=12 main)"
  git -C "$WT" checkout -q -b chore/pin
  echo two > "$WT/pin"
  echo body > "$BATS_TEST_TMPDIR/body"
  printf '#!/bin/sh\nexec /bin/sleep 0.1\n' > "$BATS_TEST_TMPDIR/bin/sleep"
  write_gh
  chmod +x "$BATS_TEST_TMPDIR/bin/gh" "$BATS_TEST_TMPDIR/bin/sleep"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"
}

# pr.json is what `pr view` reports. With a file merge-after-views holding N, the
# queue merges the branch into origin's main when the state is read for the Nth time.
write_gh() {
  printf '{"state":"OPEN","mergeCommit":null}\n' > "$GH_DIR/pr.json"
  cat > "$BATS_TEST_TMPDIR/bin/gh" <<'SH'
#!/bin/bash
echo "$*" >> "$GH_DIR/calls"
case "$1 $2" in
  "pr list") echo 7 ;;
  "pr checks") printf 'build\tpass\t1s\thttps://example.invalid/1\n' ;;
  "pr merge")
    case "$*" in *--delete-branch*)
      if [ -f "$GH_DIR/refuse-delete-branch" ]; then
        # shellcheck disable=SC2016 # gh's own words
        echo 'X Cannot use `-d` or `--delete-branch` when merge queue enabled' >&2
        exit 1
      fi ;;
    esac ;;
  "pr view")
    if [ -f "$GH_DIR/merge-after-views" ]; then
      left=$(( $(cat "$GH_DIR/merge-after-views") - 1 ))
      echo "$left" > "$GH_DIR/merge-after-views"
      if [ "$left" -eq 0 ]; then
        oid="$(git -C "$ORIGIN" commit-tree -p main -m 'two (#7)' 'chore/pin^{tree}')"
        git -C "$ORIGIN" update-ref refs/heads/main "$oid"
        printf '{"state":"MERGED","mergeCommit":{"oid":"%s"}}\n' "$oid" > "$GH_DIR/pr.json"
      fi
    fi
    while [ $# -gt 0 ]; do case "$1" in -q|--jq) q="$2" ;; esac; shift; done
    jq -r "${q:-.}" "$GH_DIR/pr.json" ;;
esac
SH
}

land() {
  run bash "$LAND" --worktree "$WT" --branch chore/pin --title "chore(pins): two" \
    --body-file "$BATS_TEST_TMPDIR/body" --paths pin
  echo "status $status: $output"   # bats prints this only when an assertion below fails
}

@test "a pull request that stays queued is never 'merged': exit 3" {
  export PR_LAND_MERGE_WAIT=1
  land
  [ "$status" -eq 3 ]
  [[ "$output" != *"merged #7"* ]]
  [[ "$output" == *"not on main after 1s (state: OPEN)"* ]]
  # its branch is what the queue will merge: still there
  git -C "$ORIGIN" show-ref --verify --quiet refs/heads/chore/pin
  run grep -c DELETE "$GH_DIR/calls"
  [ "$output" = 0 ]
}

@test "a queued pull request is waited for, and the commit printed is the merge" {
  echo 3 > "$GH_DIR/merge-after-views"
  land
  [ "$status" -eq 0 ]
  new="$(git -C "$ORIGIN" rev-parse --short=12 main)"
  [ "$new" != "$OLD_MAIN" ]
  [[ "$output" == *"merged #7 — main is $new"* ]]
  [ "$(printf '%s\n' "$output" | tail -1)" = "$new" ]
}

@test "a merge queue refuses --delete-branch: the pull request is queued without it" {
  touch "$GH_DIR/refuse-delete-branch"
  echo 1 > "$GH_DIR/merge-after-views"
  land
  [ "$status" -eq 0 ]
  [ "$(grep '^pr merge' "$GH_DIR/calls")" = "pr merge 7 -R example-org/demo --squash" ]
  # the branch is deleted, after the merge
  [ "$(tail -1 "$GH_DIR/calls")" = "api -X DELETE repos/example-org/demo/git/refs/heads/chore/pin" ]
}

@test "MERGED with a merge commit that is not on origin/main is not landed: exit 3" {
  export PR_LAND_MERGE_WAIT=1
  printf '{"state":"MERGED","mergeCommit":{"oid":"%s"}}\n' 1111111111111111111111111111111111111111 > "$GH_DIR/pr.json"
  land
  [ "$status" -eq 3 ]
  [[ "$output" != *"merged #7"* ]]
}

@test "a pull request closed without merging is a failure: exit 1" {
  printf '{"state":"CLOSED","mergeCommit":null}\n' > "$GH_DIR/pr.json"
  land
  [ "$status" -eq 1 ]
  [[ "$output" == *"closed without merging"* ]]
  [[ "$output" != *"merged #7"* ]]
}

@test "the stub gh of the deployment harness answers what pr-land.sh reads" {
  # ops/e2e/hermetic.sh runs this script against that stub, which merges for real
  ln -sf "$(dirname "$LAND")/../e2e/stubs/gh" "$BATS_TEST_TMPDIR/bin/gh"
  export E2E_ORIGIN="$ORIGIN" E2E_GH_STATE="$GH_DIR/e2e" PR_LAND_MERGE_WAIT=1
  land
  [ "$status" -eq 0 ]
  [[ "$output" == *"merged #1 — main is $(git -C "$ORIGIN" rev-parse --short=12 main)"* ]]
  [ "$(git -C "$ORIGIN" show main:pin)" = two ]
}
