#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# A release checkout on `main` (the README's clone, taken while `main` was the
# release tag's commit) with the site's own commit on top: goatbuilder's
# fresh-source check accepts it against the tag, so ansible-preflight.sh's
# trunk-branch check must not then refuse it as "diverged" (issue #2814). The
# preflight asks fresh-source's release arm (--release-only) whenever the trunk
# commit it judged against is an annotated goatbuilder/v* tag's commit. The
# function is loaded out of the real script, and the real fresh-source.sh runs
# in a fixture repository with a bare origin, so the test cannot drift.

setup() {
  ROOT="$BATS_TEST_DIRNAME/.."
  SCRIPT="$ROOT/ops/scripts/ansible-preflight.sh"
  FN="$BATS_TEST_TMPDIR/fn.sh"
  sed -n '/^goat_release_checkout() {/,/^}/p' "$SCRIPT" > "$FN"
  [ -s "$FN" ]
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.org GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.org
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  O="$BATS_TEST_TMPDIR/origin.git"
  W="$BATS_TEST_TMPDIR/work"
  C="$BATS_TEST_TMPDIR/clone"
  git init -q --bare -b main "$O"
  git init -q -b main "$W"
  mkdir -p "$W/ops/scripts" "$W/ops/ansible/roles/r/tasks" "$W/ops/ansible/group_vars/zagros_hosts" "$W/crates/goatbuilder"
  cp "$ROOT/ops/scripts/fresh-source.sh" "$W/ops/scripts/"
  printf '[package]\nname = "goatbuilder"\nversion = "9.9.9"\n' > "$W/crates/goatbuilder/Cargo.toml"
  printf -- '- debug: msg=one\n' > "$W/ops/ansible/roles/r/tasks/main.yml"
  printf 'spire_federation_enabled: false\n' > "$W/ops/ansible/group_vars/zagros_hosts/spire.yml"
  git -C "$W" add -A && git -C "$W" commit -qm "chore(release): goatbuilder 9.9.9"
  git -C "$W" tag -a goatbuilder/v9.9.9 -m "goatbuilder 9.9.9"
  git -C "$W" remote add origin "$O"
  git -C "$W" push -q origin main goatbuilder/v9.9.9
  git clone -q "$O" "$C"
  TAG_SHA="$(git -C "$C" rev-parse 'goatbuilder/v9.9.9^{commit}')"
}

judge() { # <trunk commit>
  run env -i PATH="$PATH" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 SCRIPT_DIR="$C/ops/scripts" \
    bash -c '. "$1"; goat_release_checkout "$2" origin "$3"' _ "$FN" "$C" "$1"
}

site_commit() {
  printf 'spire_federation_enabled: true\n' > "$C/ops/ansible/group_vars/zagros_hosts/spire.yml"
  git -C "$C" commit -qam "chore(zagros): publish the SPIRE bundle endpoint"
}

@test "main at the release tag with the site's own commit is the release checkout" {
  site_commit
  [ "$(git -C "$C" rev-parse --abbrev-ref HEAD)" = main ]
  judge "$TAG_SHA"
  [ "$status" -eq 0 ]
  [ "$output" = goatbuilder/v9.9.9 ]
}

@test "main at the release tag with an edited role is refused by fresh-source, naming the file" {
  printf -- '- debug: msg=two\n' > "$C/ops/ansible/roles/r/tasks/main.yml"
  git -C "$C" commit -qam "edit a role"
  judge "$TAG_SHA"
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-064"* ]]
  [[ "$output" == *"ops/ansible/roles/r/tasks/main.yml"* ]]
}

@test "main ahead of a trunk commit that no release tag names is left to the trunk-branch check" {
  printf -- '- debug: msg=three\n' > "$W/ops/ansible/roles/r/tasks/main.yml"
  git -C "$W" commit -qam "feat: main moves on" && git -C "$W" push -q origin main
  git -C "$C" pull -q --ff-only origin main
  site_commit
  judge "$(git -C "$C" rev-parse origin/main)"
  [ "$status" -eq 3 ]
  [ -z "$output" ]
}

@test "a lightweight tag at the trunk commit is no release" {
  git -C "$C" tag -d goatbuilder/v9.9.9 >/dev/null
  git -C "$C" tag goatbuilder/v9.9.9 "$TAG_SHA"
  site_commit
  judge "$TAG_SHA"
  [ "$status" -eq 3 ]
}

@test "no trunk commit (offline, nothing cached) is no release" {
  judge ""
  [ "$status" -eq 3 ]
}

@test "fresh-source --release-only exits 3 for a checkout that is not on the tag" {
  git -C "$C" checkout -q --orphan lonely && git -C "$C" commit -q -m "no history with the tag"
  run env -i PATH="$PATH" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    "$C/ops/scripts/fresh-source.sh" --repo "$C" --remote origin --release-tag goatbuilder/v9.9.9 --release-only --quiet
  [ "$status" -eq 3 ]
}

@test "fresh-source --release-only needs --release-tag" {
  run "$ROOT/ops/scripts/fresh-source.sh" --repo "$C" --remote origin --release-only
  [ "$status" -eq 2 ]
  [[ "$output" == *"--release-only needs --release-tag"* ]]
}

@test "the trunk-branch check asks for the release checkout before it calls a checkout diverged" {
  call=$(grep -n 'REL_TAG="$(goat_release_checkout "$REPO_ROOT" "$TRUNK_REMOTE" "$trunk_sha")"' "$SCRIPT" | cut -d: -f1)
  diverged=$(grep -n 'ansible-preflight: REFUSE — local $BRANCH has diverged' "$SCRIPT" | cut -d: -f1)
  behind=$(grep -n 'ansible-preflight: REFUSE — local $BRANCH is $BEHIND_COUNT' "$SCRIPT" | cut -d: -f1)
  [ -n "$call" ] && [ -n "$diverged" ] && [ -n "$behind" ]
  [ "$behind" -lt "$call" ]
  [ "$call" -lt "$diverged" ]
}

@test "the diverged refusal names the ahead case's fix, not a pull" {
  sed -n '/REFUSE — local $BRANCH has diverged/,/^EOF$/p' "$SCRIPT" > "$BATS_TEST_TMPDIR/msg"
  grep -q 'git pull --ff-only cannot fix it' "$BATS_TEST_TMPDIR/msg"
  grep -q 'switch -c <branch> && git -C $REPO_ROOT branch -f $BRANCH $ORIGIN_SHA' "$BATS_TEST_TMPDIR/msg"
}
