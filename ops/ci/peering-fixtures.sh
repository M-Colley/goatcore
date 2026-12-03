#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# peering-fixtures.sh: the container images the peering tests run on, pulled by
# digest from images this repository publishes, so a test job runs no apt while
# the image's Dockerfile has not changed.
#
#   ops/ci/peering-fixtures.sh image <name> <local tag>
#       Leaves the fixture <name> under <local tag>. While
#       peering-fixtures/<name>.Dockerfile is as peering-fixtures/pin.txt records
#       it: pulls the published image by its digest, checks that its revision
#       label is the commit pin.txt names, and tags it. No image recorded, the
#       Dockerfile changed, or the pull fails after three tries: builds the
#       Dockerfile with build_with_mirror_fallback, as before. A revision label
#       that is not the recorded commit fails (exit 1).
#   ops/ci/peering-fixtures.sh build <name> <local tag>
#       Builds peering-fixtures/<name>.Dockerfile as <local tag>, labelled with
#       this checkout's commit. The publishing workflow (peering-fixtures.yml)
#       runs it.
#   ops/ci/peering-fixtures.sh changed <name>
#       Prints changed=true when the Dockerfile differs from the one the image in
#       pin.txt was built from (or no image is recorded), else changed=false.
#   ops/ci/peering-fixtures.sh pin <name> <image>@sha256:<digest>
#       Records a published image in pin.txt: reads its revision label and the
#       Dockerfile as it was at that commit (which must be in this clone).
#   ops/ci/peering-fixtures.sh names
#       Lists the fixtures.
#
# Names: forwarder-role, forwarder-e2e, host-firewall. When GHCR_TOKEN is set,
# the pull logs in to ghcr.io with it first; otherwise it pulls anonymously.
# docs/design/ci-apt-failover.md, "Peering fixture images".
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel)"
DIR="$HERE/peering-fixtures"
PIN="$DIR/pin.txt"
NAMES="forwarder-role forwarder-e2e host-firewall"
REVISION_LABEL="org.opencontainers.image.revision"
# shellcheck source=ops/ci/docker-build-mirror-fallback.sh
. "$HERE/docker-build-mirror-fallback.sh"

say() { echo "peering-fixtures: $*" >&2; }
usage() { sed -n '4,30p' "$0" >&2; exit 2; }
known() {
  case " $NAMES " in *" $1 "*) ;; *) say "no fixture named '$1' (one of: $NAMES)"; exit 2 ;; esac
}
dockerfile_rel() { echo "${DIR#"$ROOT"/}/$1.Dockerfile"; }
# inputs <name> <commit>: one hash over the path, mode and blob id of the Dockerfile.
inputs() { git -C "$ROOT" ls-tree -r "$2" -- "$(dockerfile_rel "$1")" | sha256sum | cut -d' ' -f1; }
field() { sed -n "s/^$1\\.$2=//p" "$PIN"; }
label() { docker image inspect --format "{{ index .Config.Labels \"$REVISION_LABEL\" }}" "$1"; }
# The Dockerfile goes on stdin, with no build context: it copies nothing in.
build() {
  build_with_mirror_fallback --progress=plain --label "$REVISION_LABEL=${3:-}" -t "$2" - <"$DIR/$1.Dockerfile"
}
from_dockerfile() {
  say "$1; building $(dockerfile_rel "$2")"
  build "$2" "$3" "$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || true)"
}

cmd="${1:-}"
case "$cmd" in
  image)
    [ $# -eq 3 ] || usage
    name="$2" tag="$3"; known "$name"
    image="$(field "$name" image)"; revision="$(field "$name" revision)"
    if [ -z "$image" ]; then
      from_dockerfile "no published image is recorded for $name in ${PIN#"$ROOT"/}" "$name" "$tag"; exit
    fi
    if [ "$(inputs "$name" HEAD)" != "$(field "$name" inputs)" ]; then
      from_dockerfile "$name's Dockerfile changed since $revision" "$name" "$tag"; exit
    fi
    if [ -n "${GHCR_TOKEN:-}" ]; then
      printf '%s' "$GHCR_TOKEN" | timeout -k 5 60 docker login ghcr.io -u "${GITHUB_ACTOR:-github-actions}" --password-stdin >/dev/null 2>&1 \
        || say "ghcr.io login failed; pulling anonymously"
    fi
    n=1
    until timeout -k 10 300 docker pull -q "$image" >&2; do
      if [ "$n" -ge 3 ]; then from_dockerfile "$image did not pull after $n tries" "$name" "$tag"; exit; fi
      sleep $((n * ${PEERING_FIXTURES_PULL_WAIT:-10}))
      n=$((n + 1))
    done
    got="$(label "$image")"
    if [ "$got" != "$revision" ]; then
      echo "::error title=peering fixture::$image is labelled revision '$got', not $revision as ${PIN#"$ROOT"/} records"
      exit 1
    fi
    docker tag "$image" "$tag"
    say "$name: $image (pinned)"
    ;;
  build)
    [ $# -eq 3 ] || usage
    known "$2"
    build "$2" "$3" "$(git -C "$ROOT" rev-parse HEAD)"
    ;;
  changed)
    [ $# -eq 2 ] || usage
    known "$2"
    if [ -n "$(field "$2" image)" ] && [ "$(inputs "$2" HEAD)" = "$(field "$2" inputs)" ]; then
      echo changed=false
    else
      echo changed=true
    fi
    ;;
  pin)
    [ $# -eq 3 ] || usage
    name="$2" image="$3"; known "$name"
    case "$image" in *@sha256:*) ;; *) say "pin takes an image by digest"; exit 2 ;; esac
    docker pull -q "$image" >&2
    revision="$(label "$image")"
    [ -n "$revision" ] || { say "$image has no revision label"; exit 1; }
    sum="$(inputs "$name" "$revision")"
    tmp="$PIN.tmp"
    grep -v "^$name\\." "$PIN" > "$tmp" || true
    printf '%s.image=%s\n%s.revision=%s\n%s.inputs=%s\n' "$name" "$image" "$name" "$revision" "$name" "$sum" >> "$tmp"
    mv "$tmp" "$PIN"
    cat "$PIN"
    ;;
  names)
    # shellcheck disable=SC2086 # NAMES is a list
    printf '%s\n' $NAMES
    ;;
  *)
    usage
    ;;
esac
