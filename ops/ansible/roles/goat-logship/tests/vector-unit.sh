#!/usr/bin/env bash
# Vector unit tests of the rendered config (vector test): the front-door probe
# counters count scanner paths and the listed statuses with bounded tags, and
# drop everything else; the goat-edr transform maps goat events to OCSF.
# Renders the default config with render.yml, appends the tests in
# probe-metrics.vector-test.yaml, and runs `vector test` in the role's pinned
# Vector image with no network; then the same with logship_source_goat_edr on
# and goat-edr.vector-test.yaml.
#
# Opt-in: needs docker and the pinned Vector image already present locally
# (--pull never). Prints SKIP and exits 0 otherwise.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
image="$(sed -n 's/^logship_vector_image: "\(.*\)"$/\1/p' "$SCRIPT_DIR/../defaults/main.yml")"
if ! docker info >/dev/null 2>&1 || ! docker image inspect "$image" >/dev/null 2>&1; then
  echo "[goat-logship/vector-unit] SKIP (no docker, or $image not present locally)"; exit 0
fi
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
ansible-playbook -i localhost, --connection local "$SCRIPT_DIR/render.yml" -e out_dir="$work" >/dev/null
cat "$work/vector.yaml" "$SCRIPT_DIR/probe-metrics.vector-test.yaml" > "$work/test.yaml"
docker run --rm --pull never --network none -v "$work/test.yaml:/t.yaml:ro" "$image" test /t.yaml
# The goat-edr transform, in a render with its source on.
mkdir "$work/edr"
ansible-playbook -i localhost, --connection local "$SCRIPT_DIR/render.yml" -e out_dir="$work/edr" -e '{"logship_source_goat_edr": true}' >/dev/null
cat "$work/edr/vector.yaml" "$SCRIPT_DIR/goat-edr.vector-test.yaml" > "$work/edr/test.yaml"
docker run --rm --pull never --network none -v "$work/edr/test.yaml:/t.yaml:ro" "$image" test /t.yaml
echo "[goat-logship/vector-unit] PASS"
