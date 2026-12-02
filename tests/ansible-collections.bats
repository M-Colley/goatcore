#!/usr/bin/env bats

# Tests for ops/ci/ansible-collections.sh, in a throwaway repository, with
# stand-ins for docker and ansible-galaxy on PATH that record their calls.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
IMAGE="ghcr.io/example/ansible-collections@sha256:$(printf '%064d' 1)"

setup() {
  bin="$BATS_TEST_TMPDIR/bin"
  repo="$BATS_TEST_TMPDIR/repo"
  mkdir -p "$bin" "$repo/ops/ci/ansible-collections" "$repo/ops/ansible"
  export CALLS="$BATS_TEST_TMPDIR/calls" STATE="$BATS_TEST_TMPDIR/state"
  : >"$CALLS"
  echo 0 >"$STATE.pull"
  # What the published image holds: a requirements.yml naming one tarball.
  export IMAGE_FILES="$BATS_TEST_TMPDIR/image-files"
  mkdir -p "$IMAGE_FILES"
  printf 'collections:\n- name: ansible-posix-2.2.2.tar.gz\n  version: 2.2.2\n' >"$IMAGE_FILES/requirements.yml"
  : >"$IMAGE_FILES/ansible-posix-2.2.2.tar.gz"
  # PULL_FAILS: how many pulls fail before one passes. LABEL: the revision label.
  cat >"$bin/docker" <<'SH'
#!/bin/sh
echo "docker $*" >>"$CALLS"
case "$1" in
pull)
  n=$(cat "$STATE.pull"); echo $((n + 1)) >"$STATE.pull"
  if [ "$n" -lt "${PULL_FAILS:-0}" ]; then echo "pull denied" >&2; exit 1; fi
  ;;
image) cat "$STATE.label" ;;
create) echo cid1 ;;
cp) cp -R "$IMAGE_FILES/." "$3" ;;
esac
SH
  cat >"$bin/ansible-galaxy" <<'SH'
#!/bin/sh
echo "ansible-galaxy $* (in $(basename "$PWD"))" >>"$CALLS"
SH
  chmod 755 "$bin/docker" "$bin/ansible-galaxy"
  export PATH="$bin:$PATH" GALAXY_ATTEMPT_SECONDS=5 ANSIBLE_COLLECTIONS_PULL_WAIT=0
  unset GITHUB_OUTPUT GHCR_TOKEN

  cp "$REPO_ROOT/ops/ci/ansible-collections.sh" "$REPO_ROOT/ops/ci/ansible-galaxy-install.sh" "$repo/ops/ci/"
  cp "$REPO_ROOT/ops/ci/ansible-collections/Dockerfile" "$repo/ops/ci/ansible-collections/"
  # The repository's pin.txt with its values cleared: no image recorded.
  sed -E 's/^(image|revision|inputs)=.*/\1=/' "$REPO_ROOT/ops/ci/ansible-collections/pin.txt" >"$repo/ops/ci/ansible-collections/pin.txt"
  printf 'collections:\n  - name: ansible.posix\n    version: ">=1.5.0"\n' >"$repo/ops/ansible/requirements.yml"
  git -C "$repo" init -q
  commit "the image's commit"
  git -C "$repo" rev-parse HEAD >"$STATE.label"
  SUBJECT="$repo/ops/ci/ansible-collections.sh"
}

commit() {
  git -C "$repo" add -A
  git -C "$repo" -c user.name=t -c user.email=t@example.org -c commit.gpgsign=false commit -q -m "$1"
}

pinned() {
  "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" pin "$IMAGE" >/dev/null 2>&1
  commit "pin"
  : >"$CALLS"
  echo 0 >"$STATE.pull"
}

@test "with no image recorded, the collections come from Galaxy" {
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  [[ "$output" == *"no published image is recorded"* ]]
  [[ "$output" == *"source=galaxy"* ]]
  ! grep -q '^docker pull' "$CALLS" || false
  grep -q "ansible-galaxy collection install --timeout 60 -r $repo/ops/ansible/requirements.yml" "$CALLS"
}

@test "pin records the image, its revision and the inputs at that revision" {
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" pin "$IMAGE"
  [ "$status" -eq 0 ]
  grep -qx "image=$IMAGE" "$repo/ops/ci/ansible-collections/pin.txt"
  grep -qx "revision=$(cat "$STATE.label")" "$repo/ops/ci/ansible-collections/pin.txt"
  grep -Eqx 'inputs=[0-9a-f]{64}' "$repo/ops/ci/ansible-collections/pin.txt"
  grep -q '^# The published image' "$repo/ops/ci/ansible-collections/pin.txt"
}

@test "pin refuses an image named by tag" {
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" pin ghcr.io/example/ansible-collections:latest
  [ "$status" -eq 2 ]
}

@test "unchanged inputs install the pinned image's collections with Galaxy off" {
  pinned
  export GITHUB_OUTPUT="$BATS_TEST_TMPDIR/out"
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  grep -q "^docker pull -q $IMAGE" "$CALLS"
  grep -q 'ansible-galaxy collection install --offline -r requirements.yml (in ansible-collections\.' "$CALLS"
  grep -q "ansible-galaxy collection verify --offline -r $repo/ops/ansible/requirements.yml" "$CALLS"
  [ "$(grep -c 'collection install' "$CALLS")" -eq 1 ]
  grep -qx 'source=pinned' "$GITHUB_OUTPUT"
}

@test "a change outside the inputs still installs the pinned image" {
  pinned
  echo "readme" >"$repo/README"
  commit "unrelated"
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  [[ "$output" == *"source=pinned"* ]]
}

@test "changed requirements install from Galaxy, and pull nothing" {
  pinned
  printf 'collections:\n  - name: ansible.posix\n    version: ">=2.0.0"\n' >"$repo/ops/ansible/requirements.yml"
  commit "raise a floor"
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  [[ "$output" == *"inputs changed since"* ]]
  [[ "$output" == *"source=galaxy"* ]]
  ! grep -q '^docker pull' "$CALLS" || false
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" changed
  [ "$output" = "changed=true" ]
}

@test "changed says false while the inputs are the pinned ones" {
  pinned
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" changed
  [ "$output" = "changed=false" ]
}

@test "a pull that keeps failing falls back to Galaxy after three tries" {
  pinned
  PULL_FAILS=9 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  [ "$(grep -c '^docker pull' "$CALLS")" -eq 3 ]
  [[ "$output" == *"did not pull after 3 tries"* ]]
  [[ "$output" == *"source=galaxy"* ]]
}

@test "a pull that fails once is tried again and installs the pinned image" {
  pinned
  PULL_FAILS=1 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 0 ]
  [ "$(grep -c '^docker pull' "$CALLS")" -eq 2 ]
  [[ "$output" == *"source=pinned"* ]]
}

@test "an image labelled with another revision fails" {
  pinned
  echo 0000000000000000000000000000000000000000 >"$STATE.label"
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 1 ]
  [[ "$output" == *"is labelled revision '0000000000000000000000000000000000000000'"* ]]
  ! grep -q 'collection install' "$CALLS" || false
}

@test "an image without a requirements.yml fails, and does not reach Galaxy" {
  pinned
  rm "$IMAGE_FILES/requirements.yml"
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" install
  [ "$status" -eq 1 ]
  [[ "$output" == *"has no /collections/requirements.yml"* ]]
  ! grep -q 'collection install' "$CALLS" || false
}
