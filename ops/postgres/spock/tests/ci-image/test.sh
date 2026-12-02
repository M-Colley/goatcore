#!/usr/bin/env bash
# test.sh: ops/postgres/spock/ci-image.sh pulls the published image only while
# the image's inputs are unchanged, checks its revision label, and leaves the
# build to the job otherwise. Runs on a throwaway git repository with a
# stand-in docker first on PATH; no network, no daemon.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/../.." && pwd)/ci-image.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/ci-image-test.XXXXXX")"
trap 'rm -rf "$T"' EXIT
fails=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1" >&2; fails=$((fails + 1)); }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

R="$T/repo"; S="$R/ops/postgres/spock"
mkdir -p "$S/conf" "$S/init" "$S/build" "$S/tests" "$T/bin"
cp "$SRC" "$S/ci-image.sh"
echo 'FROM scratch' > "$S/Dockerfile"; echo a > "$S/conf/a"; echo b > "$S/init/b"; echo c > "$S/build/c"
printf '# comment kept by pin\n' > "$S/ci-image.txt"
cat > "$T/bin/docker" <<'STAND_IN'
#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
case "$1" in
  pull) [ -z "$PULL_FAILS" ] ;;
  image) echo "$LABEL" ;;
  tag) : ;;
esac
STAND_IN
chmod +x "$T/bin/docker"
g() { git -C "$R" -c user.name=t -c user.email=t@example.org "$@"; }
g init -q; g add -A; g commit -qm one
REV="$(g rev-parse HEAD)"
export PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" LABEL="$REV" PULL_FAILS="" CI_IMAGE_PULL_WAIT=0
IMG="ghcr.io/example/postgres-spock@sha256:$(printf 'a%.0s' $(seq 64))"

"$S/ci-image.sh" pin "$IMG" > /dev/null
check "pin records the image, its revision label and the inputs" \
  "grep -qx 'image=$IMG' '$S/ci-image.txt' && grep -qx 'revision=$REV' '$S/ci-image.txt' && grep -q '^inputs=[0-9a-f]\{64\}$' '$S/ci-image.txt' && grep -qx '# comment kept by pin' '$S/ci-image.txt'"
g add -A; g commit -qm pinned
# A change outside the inputs (tests/) leaves the image as published.
echo t > "$S/tests/t"; g add -A; g commit -qm tests

check "unchanged inputs: changed=false" "[ \"\$('$S/ci-image.sh' changed)\" = changed=false ]"
: > "$DOCKER_LOG"; export GITHUB_OUTPUT="$T/out"; : > "$GITHUB_OUTPUT"
check "unchanged inputs: load pulls by digest and tags it" \
  "[ \"\$('$S/ci-image.sh' load local:tag 2>/dev/null)\" = pulled=true ] && grep -qx 'pull $IMG' '$DOCKER_LOG' && grep -qx 'tag $IMG local:tag' '$DOCKER_LOG'"
check "the result goes to GITHUB_OUTPUT" "grep -qx pulled=true '$GITHUB_OUTPUT'"
unset GITHUB_OUTPUT

: > "$DOCKER_LOG"
check "a revision label not the recorded commit fails" \
  "! LABEL=0000000 '$S/ci-image.sh' load local:tag > /dev/null 2>&1 && ! grep -q '^tag' '$DOCKER_LOG'"
: > "$DOCKER_LOG"
check "a pull that keeps failing leaves the build to the job after three tries" \
  "[ \"\$(PULL_FAILS=1 '$S/ci-image.sh' load local:tag 2>/dev/null)\" = pulled=false ] && [ \"\$(grep -c '^pull' '$DOCKER_LOG')\" = 3 ]"

echo 'FROM scratch AS changed' > "$S/Dockerfile"; g add -A; g commit -qm changed
: > "$DOCKER_LOG"
check "changed inputs: changed=true" "[ \"\$('$S/ci-image.sh' changed)\" = changed=true ]"
check "changed inputs: load pulls nothing and leaves the build to the job" \
  "[ \"\$('$S/ci-image.sh' load local:tag 2>/dev/null)\" = pulled=false ] && [ ! -s '$DOCKER_LOG' ]"

[ "$fails" = 0 ] || { echo "$fails failed" >&2; exit 1; }
echo "all passed"
