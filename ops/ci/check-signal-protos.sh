#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Gate 6 of ADR 1315 (docs/design/contract-compatibility-gates.md, 3.5): the
# signal RPC protobufs under signal-server/proto, the one module of the root
# buf.yaml. `buf lint` holds them to the STANDARD rules (with the exemptions
# buf.yaml lists), and `buf breaking`, category FILE, holds them to their
# version at the last goatcore release: the newest goatcore/v<x.y.z> tag
# reachable from HEAD and not on HEAD. Files that did not exist at that tag are
# new: the gate says so and passes. The gate only reads the files.
#
# Usage: ops/ci/check-signal-protos.sh     (BUF=<path> picks the buf binary)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
BUF="${BUF:-buf}"

tag=$(git tag --merged HEAD --no-contains HEAD -l 'goatcore/v*' --sort=-v:refname |
    grep -E '^goatcore/v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true)
if [ -z "$tag" ]; then
    echo "check-signal-protos: no goatcore/v<x.y.z> tag reachable from HEAD; check out with fetch-depth: 0" >&2
    exit 1
fi

"$BUF" build
"$BUF" lint
echo "check-signal-protos: signal-server/proto passes buf lint (STANDARD, exemptions in buf.yaml)"

if ! git cat-file -e "$tag:signal-server/proto" 2>/dev/null; then
    echo "check-signal-protos: signal-server/proto is new since $tag: nothing to compare"
    exit 0
fi

# The release has no buf.yaml for this module, so the against side is read as a
# plain directory; the rules are this tree's.
"$BUF" breaking --against ".git#tag=$tag,subdir=signal-server/proto"
echo "check-signal-protos: signal-server/proto holds to $tag (buf breaking, FILE)"
