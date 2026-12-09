#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Record the enrollment bundle fixture of one goatcore release (ADR 1315,
# gate 4): build record/main.go in the release's own tree and keep what its
# Marshal writes as testdata/compat/<tag, / as ->.cbor.
#
#   ops/enrollment/bundle/testdata/compat/record.sh goatcore/v0.7.3
set -euo pipefail

tag=${1:?usage: record.sh goatcore/v<x.y.z>}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
git -C "$repo" rev-parse --verify --quiet "refs/tags/$tag" >/dev/null || {
  echo "record.sh: no tag $tag (git fetch --tags)" >&2
  exit 2
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -C "$repo" archive "$tag" ops/enrollment | tar -x -C "$tmp"
mkdir -p "$tmp/ops/enrollment/cmd/compat-record"
cp "$here/record/main.go" "$tmp/ops/enrollment/cmd/compat-record/main.go"

out="$here/${tag//\//-}.cbor"
(cd "$tmp/ops/enrollment" && go run ./cmd/compat-record) >"$tmp/fixture.cbor"
mv "$tmp/fixture.cbor" "$out"
echo "record.sh: $tag -> ${out#"$repo"/} ($(wc -c <"$out") bytes)"
