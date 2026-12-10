#!/usr/bin/env bash
# ci-image.sh: the postgres-spock image a CI job runs, without building it when
# nothing that goes into it has changed.
#
#   ops/postgres/spock/ci-image.sh changed
#       Prints changed=true when the image's inputs (Dockerfile, conf/, init/,
#       build/) differ from those the published image in ci-image.txt was
#       built from, else changed=false.
#   ops/postgres/spock/ci-image.sh scope
#       Prints scope=published when the inputs are the published image's,
#       scope=overlay when only conf/ or init/ differ (overlay makes the
#       image), else scope=full (only a build from the sources makes it).
#   ops/postgres/spock/ci-image.sh load <local tag>
#       Inputs unchanged: pulls the published image by its digest, checks that
#       its revision label is the commit ci-image.txt names, tags it <local
#       tag> and prints pulled=true. Inputs changed, or the pull fails after
#       three tries: prints pulled=false and the job builds the image itself.
#       A revision label that is not the recorded commit fails (exit 1).
#   ops/postgres/spock/ci-image.sh ensure <local tag>
#       The one step a job runs for the image: load's published image while
#       the inputs are unchanged; else a build from the sources (docker build,
#       native arch, no build cache); else, when that build did not finish and
#       only conf/ or init/ changed, overlay's image. Prints source=published,
#       built or overlay (and overlay's overlay_id). A Dockerfile or build/
#       change whose build did not finish fails (exit 1) naming it.
#   ops/postgres/spock/ci-image.sh overlay <local tag>
#       For a job whose own build failed (an outside package source down) when
#       only conf/ or init/ changed: the Dockerfile copies those files in and
#       no later step reads them, so the published image with this tree's
#       conf/ and init/ copied over it is the image a build would make. Pulls
#       the published image by its digest, checks its revision label, builds
#       that overlay as <local tag>, prints a warning with the image's id (for
#       a comparison with a later build from sources) and overlaid=true. A
#       Dockerfile or build/ that differs from the published image's fails
#       (exit 1) naming it: those layers can only be built from sources.
#   ops/postgres/spock/ci-image.sh overlay-file <path>
#       Writes the Dockerfile overlay builds, on the published image by
#       digest, to <path>, for a job that builds it itself (the reproducible
#       check builds it twice); refuses as overlay does when the Dockerfile or
#       build/ changed.
#   ops/postgres/spock/ci-image.sh pin <image>@sha256:<digest>
#       Rewrites ci-image.txt for a published image: reads its revision label
#       and records the inputs as they were at that commit (which must be in
#       this clone), and the Dockerfile's and build/'s own hashes, which
#       overlay compares without the commit. A layered image (labelled
#       org.goat.postgres-spock.build=layered) also records layered_on=, the
#       image by digest whose package layers it carries.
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
# hash_of <commit> <path>: the same hash over one input.
hash_of() { git -C "$ROOT" ls-tree -r "$1" -- "$REL/$2" | sha256sum | cut -d' ' -f1; }
field() { sed -n "s/^$1=//p" "$PIN"; }
out() {
  echo "$1"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "$1" >> "$GITHUB_OUTPUT"; fi
}
label() {
  docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$1"
}
# package_differ: the package-layer inputs (Dockerfile, build/) that differ
# from the published image's, space-separated; empty when none. Exits 1 when
# ci-image.txt records no hash for one.
package_differ() {
  differ=""
  for key in dockerfile build; do
    want="$(field "$key")"
    if [ -z "$want" ]; then
      echo "ci-image: ci-image.txt records no $key hash; pin the published image again (ci-image.sh pin)" >&2
      exit 1
    fi
    if [ "$key" = dockerfile ]; then part=Dockerfile; shown=Dockerfile; else part=build; shown=build/; fi
    if [ "$(hash_of HEAD "$part")" != "$want" ]; then differ="$differ $shown"; fi
  done
  echo "${differ# }"
}
# refuse_package_change <differ>: the refusal when the package layers changed.
refuse_package_change() {
  if [ -n "$1" ]; then
    echo "ci-image: the image's package layers changed since $(field revision) ($1): they are built from sources only" >&2
    exit 1
  fi
}
# overlay_dockerfile: the published image with this tree's conf/ and init/,
# by the Dockerfile's own COPY lines; init/ is emptied first, so a script
# this tree removed is gone, as in a build.
overlay_dockerfile() {
  cat <<OVERLAY
FROM $(field image)
USER root
RUN rm -rf /docker-entrypoint-initdb.d/* /docker-entrypoint-initdb.d/.[!.]*
COPY conf/postgresql.conf /etc/postgresql/postgresql.conf
COPY conf/pg_hba.conf     /etc/postgresql/pg_hba.conf
COPY init/ /docker-entrypoint-initdb.d/
USER postgres
OVERLAY
}
# pull_published <image>: pulls it, up to three tries.
pull_published() {
  n=1
  until docker pull "$1" >&2; do
    if [ "$n" -ge 3 ]; then
      echo "ci-image: $1 did not pull after $n tries" >&2
      return 1
    fi
    sleep $((n * ${CI_IMAGE_PULL_WAIT:-10}))
    n=$((n + 1))
  done
}

case "${1:-}" in
  scope)
    if [ "$(inputs HEAD)" = "$(field inputs)" ]; then
      out scope=published
      exit 0
    fi
    differ="$(package_differ)"
    if [ -z "$differ" ]; then
      out scope=overlay
    else
      out scope=full
    fi
    ;;
  overlay-file)
    path="${2:?usage: ci-image.sh overlay-file <path>}"
    differ="$(package_differ)"
    refuse_package_change "$differ"
    overlay_dockerfile > "$path"
    echo "ci-image: $path is the overlay of $(field image) with this tree's conf/ and init/" >&2
    ;;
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
    if ! pull_published "$image"; then
      echo "ci-image: the job builds it" >&2
      out pulled=false
      exit 0
    fi
    got="$(label "$image")"
    if [ "$got" != "$revision" ]; then
      echo "ci-image: $image is labelled revision '$got', not $revision as ci-image.txt records" >&2
      exit 1
    fi
    docker tag "$image" "$tag"
    echo "ci-image: $tag is $image, built from $revision" >&2
    out pulled=true
    ;;
  ensure)
    tag="${2:?usage: ci-image.sh ensure <local tag>}"
    loaded="$(GITHUB_OUTPUT='' "$0" load "$tag")"
    if [ "$loaded" = pulled=true ]; then
      out source=published
      exit 0
    fi
    if docker build -t "$tag" "$HERE" >&2; then
      out source=built
      exit 0
    fi
    echo "ci-image: the build from sources did not finish" >&2
    overlaid="$(GITHUB_OUTPUT='' "$0" overlay "$tag")"
    out source=overlay
    out "$(printf '%s\n' "$overlaid" | grep '^overlay_id=')"
    ;;
  overlay)
    tag="${2:?usage: ci-image.sh overlay <local tag>}"
    image="$(field image)"; revision="$(field revision)"
    differ="$(package_differ)"
    refuse_package_change "$differ"
    pull_published "$image" || exit 1
    got="$(label "$image")"
    if [ "$got" != "$revision" ]; then
      echo "ci-image: $image is labelled revision '$got', not $revision as ci-image.txt records" >&2
      exit 1
    fi
    overlay_dockerfile | docker build -t "$tag" --label "org.opencontainers.image.base.name=$image" -f - "$HERE" >&2
    id="$(docker image inspect --format '{{.Id}}' "$tag")"
    msg="ci-image: $tag is an overlay: $image (built from $revision) with this tree's conf/ and init/, because the job's build did not finish; image id $id"
    echo "$msg" >&2
    if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning title=postgres-spock overlay::$msg" >&2; fi
    out overlaid=true
    out "overlay_id=$id"
    ;;
  pin)
    image="${2:?usage: ci-image.sh pin <image>@sha256:<digest>}"
    case "$image" in *@sha256:*) ;; *) echo "ci-image: pin takes an image by digest" >&2; exit 2 ;; esac
    docker pull "$image" >&2
    revision="$(label "$image")"
    [ -n "$revision" ] || { echo "ci-image: $image has no revision label" >&2; exit 1; }
    tmp="$PIN.tmp"
    sed -n '/^#/p' "$PIN" > "$tmp"
    printf 'image=%s\nrevision=%s\ninputs=%s\ndockerfile=%s\nbuild=%s\n' "$image" "$revision" "$(inputs "$revision")" \
      "$(hash_of "$revision" Dockerfile)" "$(hash_of "$revision" build)" >> "$tmp"
    # A layered image (the workflow's fallback when a push's source build did
    # not finish) names the image it was layered on; the pin says so.
    kind="$(docker image inspect --format '{{ index .Config.Labels "org.goat.postgres-spock.build" }}' "$image")"
    if [ "$kind" = layered ]; then
      printf 'layered_on=%s\n' "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.base.name" }}' "$image")" >> "$tmp"
    fi
    mv "$tmp" "$PIN"
    cat "$PIN"
    ;;
  *)
    sed -n '2,/^set -euo/p' "$0" | sed '$d' >&2
    exit 2
    ;;
esac
