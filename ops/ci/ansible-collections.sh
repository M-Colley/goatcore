#!/usr/bin/env bash
# ansible-collections.sh: the Ansible collections a CI job installs, from an
# image this repository publishes, not from Ansible Galaxy, while nothing that
# goes into that image has changed.
#
#   ops/ci/ansible-collections.sh install
#       The inputs (ops/ansible/requirements.yml and
#       ops/ci/ansible-collections/Dockerfile) are as ansible-collections/pin.txt
#       records them: pulls the published image by its digest, checks that its
#       revision label is the commit pin.txt names, and installs its
#       collections with Galaxy switched off (install-image). No image
#       recorded, the inputs changed, or the pull fails after three tries:
#       installs from Galaxy through ops/ci/ansible-galaxy-install.sh, as before.
#       A revision label that is not the recorded commit fails (exit 1).
#   ops/ci/ansible-collections.sh install-image <image>
#       Installs the collections in <image> with `ansible-galaxy collection
#       install --offline`, then checks each installed collection against its
#       own manifest.
#   ops/ci/ansible-collections.sh changed
#       Prints changed=true when the inputs differ from those the image in
#       pin.txt was built from (or no image is recorded), else changed=false.
#   ops/ci/ansible-collections.sh build <local tag>
#       Downloads the collections ops/ansible/requirements.yml resolves to, with
#       their dependencies, from Galaxy, and builds the image <local tag>,
#       labelled with this checkout's commit. Only this command reaches Galaxy
#       on purpose; the publishing workflow (ansible-collections.yml) runs it.
#   ops/ci/ansible-collections.sh pin <image>@sha256:<digest>
#       Rewrites pin.txt for a published image: reads its revision label and
#       records the inputs as they were at that commit (which must be in this
#       clone).
#
# Each key=value line is also appended to $GITHUB_OUTPUT when it is set. When
# GHCR_TOKEN is set, the pull logs in to ghcr.io with it first; otherwise it
# pulls anonymously.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel)"
PIN="$HERE/ansible-collections/pin.txt"
DOCKERFILE="$HERE/ansible-collections/Dockerfile"
REQ_REL="ops/ansible/requirements.yml"
INPUTS="$REQ_REL ${DOCKERFILE#"$ROOT"/}"
REVISION_LABEL="org.opencontainers.image.revision"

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
say() { echo "ansible-collections: $*" >&2; }
label() {
  docker image inspect --format "{{ index .Config.Labels \"$REVISION_LABEL\" }}" "$1"
}
from_galaxy() {
  say "$1; installing from Galaxy"
  out source=galaxy
  exec "$HERE/ansible-galaxy-install.sh" -r "$ROOT/$REQ_REL"
}
install_image() {
  image="$1"
  dir="$(mktemp -d "${TMPDIR:-/tmp}/ansible-collections.XXXXXX")"
  # A scratch image has no command; create needs one, and it is never run.
  cid="$(docker create "$image" /collections)"
  if ! docker cp "$cid:/collections/." "$dir" >&2; then
    docker rm "$cid" >/dev/null 2>&1 || true
    say "$image holds no /collections"
    exit 1
  fi
  docker rm "$cid" >/dev/null
  [ -f "$dir/requirements.yml" ] || { say "$image has no /collections/requirements.yml"; exit 1; }
  # The requirements.yml that `collection download` wrote names each tarball by
  # a path relative to its own directory.
  (cd "$dir" && ansible-galaxy collection install --offline -r requirements.yml) >&2 \
    || { rc=$?; echo "::error title=ansible collections::installing the collections in $image failed (exit $rc), with Galaxy switched off; see the lines above"; exit "$rc"; }
  ansible-galaxy collection verify --offline -r "$ROOT/$REQ_REL" >&2 \
    || { rc=$?; echo "::error title=ansible collections::a collection installed from $image does not match its manifest (exit $rc)"; exit "$rc"; }
  say "every collection from $image matches its manifest"
}

case "${1:-}" in
  install)
    image="$(field image)"; revision="$(field revision)"
    [ -n "$image" ] || from_galaxy "no published image is recorded in ${PIN#"$ROOT"/}"
    [ "$(inputs HEAD)" = "$(field inputs)" ] || from_galaxy "the collections' inputs changed since $revision"
    if [ -n "${GHCR_TOKEN:-}" ]; then
      printf '%s' "$GHCR_TOKEN" | timeout -k 5 60 docker login ghcr.io -u "${GITHUB_ACTOR:-github-actions}" --password-stdin >/dev/null 2>&1 \
        || say "ghcr.io login failed; pulling anonymously"
    fi
    n=1
    until timeout -k 10 300 docker pull -q "$image" >&2; do
      if [ "$n" -ge 3 ]; then from_galaxy "$image did not pull after $n tries"; fi
      sleep $((n * ${ANSIBLE_COLLECTIONS_PULL_WAIT:-10}))
      n=$((n + 1))
    done
    got="$(label "$image")"
    if [ "$got" != "$revision" ]; then
      echo "::error title=ansible collections::$image is labelled revision '$got', not $revision as ${PIN#"$ROOT"/} records"
      exit 1
    fi
    install_image "$image"
    out source=pinned
    ;;
  install-image)
    install_image "${2:?usage: ansible-collections.sh install-image <image>}"
    ;;
  changed)
    if [ -n "$(field image)" ] && [ "$(inputs HEAD)" = "$(field inputs)" ]; then out changed=false; else out changed=true; fi
    ;;
  build)
    tag="${2:?usage: ansible-collections.sh build <local tag>}"
    dir="$(mktemp -d "${TMPDIR:-/tmp}/ansible-collections.XXXXXX")"
    timeout -k 10 600 ansible-galaxy collection download --timeout 60 -r "$ROOT/$REQ_REL" -p "$dir" >&2
    docker build -q --label "$REVISION_LABEL=$(git -C "$ROOT" rev-parse HEAD)" -f "$DOCKERFILE" -t "$tag" "$dir" >&2
    say "$tag holds:"
    sed -n 's/^- name: /  /p' "$dir/requirements.yml" >&2
    ;;
  pin)
    image="${2:?usage: ansible-collections.sh pin <image>@sha256:<digest>}"
    case "$image" in *@sha256:*) ;; *) say "pin takes an image by digest"; exit 2 ;; esac
    docker pull -q "$image" >&2
    revision="$(label "$image")"
    [ -n "$revision" ] || { say "$image has no revision label"; exit 1; }
    tmp="$PIN.tmp"
    sed -n '/^#/p' "$PIN" > "$tmp"
    printf 'image=%s\nrevision=%s\ninputs=%s\n' "$image" "$revision" "$(inputs "$revision")" >> "$tmp"
    mv "$tmp" "$PIN"
    cat "$PIN"
    ;;
  *)
    sed -n '2,33p' "$0" >&2
    exit 2
    ;;
esac
