#!/usr/bin/env bash
# test.sh: ops/postgres/spock/ci-image.sh pulls the published image only while
# the image's inputs are unchanged, checks its revision label, and leaves the
# build to the job otherwise; when the job's build fails and only conf/ or
# init/ changed, overlay puts them on the published image, and a change to the
# Dockerfile or build/ fails by name. Runs on a throwaway git repository with a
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
  image) case "$*" in *.Id*) echo "sha256:$(printf 'f%.0s' $(seq 64))" ;; *postgres-spock.build*) echo "$KIND" ;; *base.name*) echo "$BASE" ;; *) echo "$LABEL" ;; esac ;;
  tag) : ;;
  build) case "$*" in *" -f - "*) cat > "$BUILD_STDIN" ;; *) [ -z "$BUILD_FAILS" ] ;; esac ;;
esac
STAND_IN
chmod +x "$T/bin/docker"
g() { git -C "$R" -c user.name=t -c user.email=t@example.org "$@"; }
g init -q; g add -A; g commit -qm one
REV="$(g rev-parse HEAD)"
export PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" BUILD_STDIN="$T/build.stdin" LABEL="$REV" KIND="" BASE="" PULL_FAILS="" BUILD_FAILS="" CI_IMAGE_PULL_WAIT=0
IMG="ghcr.io/example/postgres-spock@sha256:$(printf 'a%.0s' $(seq 64))"

"$S/ci-image.sh" pin "$IMG" > /dev/null
check "pin records the image, its revision label and the inputs" \
  "grep -qx 'image=$IMG' '$S/ci-image.txt' && grep -qx 'revision=$REV' '$S/ci-image.txt' && grep -q '^inputs=[0-9a-f]\{64\}$' '$S/ci-image.txt' && grep -qx '# comment kept by pin' '$S/ci-image.txt'"
check "pin records the Dockerfile's and build/'s own hashes, which overlay reads in a shallow clone" \
  "grep -q '^dockerfile=[0-9a-f]\{64\}$' '$S/ci-image.txt' && grep -q '^build=[0-9a-f]\{64\}$' '$S/ci-image.txt'"
check "pin of an image built from the sources records no layered_on" "! grep -q '^layered_on=' '$S/ci-image.txt'"
cp "$S/ci-image.txt" "$T/pin.kept"
KIND=layered BASE="ghcr.io/example/postgres-spock@sha256:$(printf 'b%.0s' $(seq 64))" "$S/ci-image.sh" pin "$IMG" > /dev/null
check "pin of a layered image records the image it was layered on" \
  "grep -qx 'layered_on=ghcr.io/example/postgres-spock@sha256:$(printf 'b%.0s' $(seq 64))' '$S/ci-image.txt'"
cp "$T/pin.kept" "$S/ci-image.txt"
g add -A; g commit -qm pinned
# A change outside the inputs (tests/) leaves the image as published.
echo t > "$S/tests/t"; g add -A; g commit -qm tests

check "unchanged inputs: changed=false" "[ \"\$('$S/ci-image.sh' changed)\" = changed=false ]"
: > "$DOCKER_LOG"
check "ensure, unchanged inputs: the published image, and no build" \
  "[ \"\$('$S/ci-image.sh' ensure local:tag 2>/dev/null < /dev/null)\" = source=published ] && grep -q '^tag ' '$DOCKER_LOG' && ! grep -q '^build' '$DOCKER_LOG'"
: > "$DOCKER_LOG"
check "ensure with a revision label not the recorded commit fails, and builds nothing" \
  "! LABEL=0000000 '$S/ci-image.sh' ensure local:tag > /dev/null 2>&1 < /dev/null && ! grep -q '^build' '$DOCKER_LOG'"
check "unchanged inputs: scope=published" "[ \"\$('$S/ci-image.sh' scope)\" = scope=published ]"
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

# overlay: the job's build failed (an outside package source down).
echo 'new init' > "$S/init/c.sql"; echo a2 > "$S/conf/a"; g add -A; g commit -qm init-and-conf
: > "$DOCKER_LOG"
check "ensure, conf/ and init/ changed: builds from the sources and pulls nothing" \
  "[ \"\$('$S/ci-image.sh' ensure local:tag 2>/dev/null < /dev/null)\" = source=built ] && grep -q '^build -t local:tag ' '$DOCKER_LOG' && ! grep -q '^pull' '$DOCKER_LOG'"
: > "$DOCKER_LOG"
export GITHUB_OUTPUT="$T/ensure.out"; : > "$GITHUB_OUTPUT"
o="$(BUILD_FAILS=1 "$S/ci-image.sh" ensure local:tag 2>"$T/err" < /dev/null)" || true
check "ensure, conf/ and init/ changed, the build fails: the overlay, with its image id" \
  "printf '%s\\n' \"\$o\" | grep -qx source=overlay && grep -qx source=overlay '$GITHUB_OUTPUT' && grep -q '^overlay_id=sha256:f' '$GITHUB_OUTPUT' && ! grep -q '^pulled=' '$GITHUB_OUTPUT' && grep -q 'sha256:ffff' '$T/err' && grep -q '^build .* -f - ' '$DOCKER_LOG'"
unset GITHUB_OUTPUT
check "conf/ and init/ changed: scope=overlay" "[ \"\$('$S/ci-image.sh' scope)\" = scope=overlay ]"
: > "$DOCKER_LOG"
check "overlay-file writes the overlay's Dockerfile on the published digest, and touches no image" \
  "'$S/ci-image.sh' overlay-file '$T/overlay.Dockerfile' 2>/dev/null && head -1 '$T/overlay.Dockerfile' | grep -qx 'FROM $IMG' && grep -qx 'COPY init/ /docker-entrypoint-initdb.d/' '$T/overlay.Dockerfile' && tail -1 '$T/overlay.Dockerfile' | grep -qx 'USER postgres' && [ ! -s '$DOCKER_LOG' ]"
: > "$DOCKER_LOG"; : > "$BUILD_STDIN"; export GITHUB_OUTPUT="$T/out"; : > "$GITHUB_OUTPUT"
rc=0
# shellcheck disable=SC2034 # o is read in the check below, inside its eval
o="$("$S/ci-image.sh" overlay local:tag 2>"$T/err")" || rc=$?
check "conf/ and init/ changed: overlay builds on the published image by digest" \
  "[ $rc = 0 ] && grep -qx 'pull $IMG' '$DOCKER_LOG' && grep -qx 'FROM $IMG' '$BUILD_STDIN' && grep -q '^build -t local:tag ' '$DOCKER_LOG'"
check "overlay replaces the two config files and every init script, as the Dockerfile copies them" \
  "grep -qx 'COPY conf/postgresql.conf /etc/postgresql/postgresql.conf' '$BUILD_STDIN' && grep -qx 'COPY conf/pg_hba.conf     /etc/postgresql/pg_hba.conf' '$BUILD_STDIN' && grep -q 'rm -rf /docker-entrypoint-initdb.d/' '$BUILD_STDIN' && grep -qx 'COPY init/ /docker-entrypoint-initdb.d/' '$BUILD_STDIN' && tail -1 '$BUILD_STDIN' | grep -qx 'USER postgres'"
check "overlay says so in the log, with the image's id for a later comparison" \
  "grep -q 'overlay' '$T/err' && grep -q 'sha256:ffff' '$T/err' && printf '%s\n' \"\$o\" | grep -qx overlaid=true && grep -q '^overlay_id=sha256:f' '$GITHUB_OUTPUT'"
unset GITHUB_OUTPUT
: > "$DOCKER_LOG"
check "overlay with a published image that will not pull fails" \
  "! PULL_FAILS=1 '$S/ci-image.sh' overlay local:tag > /dev/null 2>&1 && ! grep -q '^build' '$DOCKER_LOG'"
: > "$DOCKER_LOG"
check "overlay with a revision label not the recorded commit fails" \
  "! LABEL=0000000 '$S/ci-image.sh' overlay local:tag > /dev/null 2>&1 && ! grep -q '^build' '$DOCKER_LOG'"
echo c2 > "$S/build/c"; g add -A; g commit -qm build-changed
: > "$DOCKER_LOG"
check "ensure, build/ changed, the build fails: fails naming build/, with no overlay" \
  "! BUILD_FAILS=1 '$S/ci-image.sh' ensure local:tag > /dev/null 2>'$T/err' < /dev/null && grep -q 'build/' '$T/err' && ! grep -q -- ' -f - ' '$DOCKER_LOG'"
check "ensure, build/ changed: builds from the sources" \
  "[ \"\$('$S/ci-image.sh' ensure local:tag 2>/dev/null < /dev/null)\" = source=built ]"
: > "$DOCKER_LOG"
check "build/ changed: scope=full" "[ \"\$('$S/ci-image.sh' scope)\" = scope=full ]"
check "build/ changed: overlay-file refuses naming build/, and writes nothing" \
  "! '$S/ci-image.sh' overlay-file '$T/refused.Dockerfile' 2>'$T/err' && grep -q 'build/' '$T/err' && [ ! -e '$T/refused.Dockerfile' ]"
check "build/ changed: overlay fails naming build/, and pulls nothing" \
  "! '$S/ci-image.sh' overlay local:tag > /dev/null 2>'$T/err' && grep -q 'build/' '$T/err' && [ ! -s '$DOCKER_LOG' ]"
echo c > "$S/build/c"; g add -A; g commit -qm build-back

echo 'FROM scratch AS changed' > "$S/Dockerfile"; g add -A; g commit -qm changed
# scope's result goes to GITHUB_OUTPUT too.
export GITHUB_OUTPUT="$T/out"; : > "$GITHUB_OUTPUT"; "$S/ci-image.sh" scope > /dev/null || true
check "scope's result goes to GITHUB_OUTPUT" "grep -qx scope=full '$GITHUB_OUTPUT'"
unset GITHUB_OUTPUT
: > "$DOCKER_LOG"
check "Dockerfile changed: scope=full" "[ \"\$('$S/ci-image.sh' scope)\" = scope=full ]"
check "Dockerfile changed: overlay fails naming the Dockerfile, and pulls nothing" \
  "! '$S/ci-image.sh' overlay local:tag > /dev/null 2>'$T/err' && grep -q 'Dockerfile' '$T/err' && ! grep -q 'build/' '$T/err' && [ ! -s '$DOCKER_LOG' ]"
: > "$DOCKER_LOG"
check "changed inputs: changed=true" "[ \"\$('$S/ci-image.sh' changed)\" = changed=true ]"
check "changed inputs: load pulls nothing and leaves the build to the job" \
  "[ \"\$('$S/ci-image.sh' load local:tag 2>/dev/null)\" = pulled=false ] && [ ! -s '$DOCKER_LOG' ]"

[ "$fails" = 0 ] || { echo "$fails failed" >&2; exit 1; }
echo "all passed"
