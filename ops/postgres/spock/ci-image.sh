#!/usr/bin/env bash
# ci-image.sh: the postgres-spock image a CI job runs, without building it when
# nothing that goes into it has changed.
#
#   ops/postgres/spock/ci-image.sh changed
#       Prints changed=true when the image's inputs (Dockerfile, conf/, init/,
#       build/) differ from those the published image in ci-image.txt was
#       built from, else changed=false.
#   ops/postgres/spock/ci-image.sh load <local tag>
#       Inputs unchanged: pulls the published image by its digest, checks that
#       its revision label is the commit ci-image.txt names, tags it <local
#       tag> and prints pulled=true. Inputs changed, or the pull fails after
#       three tries: prints pulled=false and the job builds the image itself.
#       A revision label that is not the recorded commit fails (exit 1).
#   ops/postgres/spock/ci-image.sh pin <image>@sha256:<digest>
#       Rewrites ci-image.txt for a published image: reads its revision label
#       and records the inputs as they were at that commit (which must be in
#       this clone).
#
# Each key=value line is also appended to $GITHUB_OUTPUT when it is set.
# Building the image fetches packages from outside sources; a job that only
# runs the image does not need them while the published image is current.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel)"
PIN="$HERE/ci-image.txt"
REL="${HERE#"$ROOT"/}"
INPUTS="$REL/Dockerfile $REL/conf $REL/init $REL/build"

# inputs <commit>: one hash over the path, mode and blob id of every input file.
inputs() {
  # shellcheck disable=SC2086 # INPUTS is a list of paths
  git -C "$ROOT" ls-tree -r "$1" -- $INPUTS | sha256sum | cut -d' ' -f1
}
field() { sed -n "s/^$1=//p" "$PIN"; }
out() {
  echo "$1"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "$1" >> "$GITHUB_OUTPUT"; fi
}
label() {
  docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$1"
}

case "${1:-}" in
  changed)
    if [ "$(inputs HEAD)" = "$(field inputs)" ]; then out changed=false; else out changed=true; fi
    ;;
  load)
    tag="${2:?usage: ci-image.sh load <local tag>}"
    image="$(field image)"; revision="$(field revision)"
    if [ "$(inputs HEAD)" != "$(field inputs)" ]; then
      echo "ci-image: the image's inputs changed since $revision; the job builds it" >&2
      out pulled=false
      exit 0
    fi
    n=1
    until docker pull "$image" >&2; do
      if [ "$n" -ge 3 ]; then
        echo "ci-image: $image did not pull after $n tries; the job builds it" >&2
        out pulled=false
        exit 0
      fi
      sleep $((n * ${CI_IMAGE_PULL_WAIT:-10}))
      n=$((n + 1))
    done
    got="$(label "$image")"
    if [ "$got" != "$revision" ]; then
      echo "ci-image: $image is labelled revision '$got', not $revision as ci-image.txt records" >&2
      exit 1
    fi
    docker tag "$image" "$tag"
    echo "ci-image: $tag is $image, built from $revision" >&2
    out pulled=true
    ;;
  pin)
    image="${2:?usage: ci-image.sh pin <image>@sha256:<digest>}"
    case "$image" in *@sha256:*) ;; *) echo "ci-image: pin takes an image by digest" >&2; exit 2 ;; esac
    docker pull "$image" >&2
    revision="$(label "$image")"
    [ -n "$revision" ] || { echo "ci-image: $image has no revision label" >&2; exit 1; }
    tmp="$PIN.tmp"
    sed -n '/^#/p' "$PIN" > "$tmp"
    printf 'image=%s\nrevision=%s\ninputs=%s\n' "$image" "$revision" "$(inputs "$revision")" >> "$tmp"
    mv "$tmp" "$PIN"
    cat "$PIN"
    ;;
  *)
    sed -n '2,22p' "$0" >&2
    exit 2
    ;;
esac
