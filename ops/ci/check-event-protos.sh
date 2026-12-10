#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Gate 5 of ADR 1315 (docs/design/contract-compatibility-gates.md, 3.4):
# `buf breaking`, category WIRE_JSON (proto/events/buf.yaml), holds the event
# protobufs under proto/events to their version at the last goat-cli release:
# the newest goat-cli-v<x.y.z> tag reachable from HEAD and not on HEAD. Files
# that did not exist at that tag are new: the gate says so and passes.
#
# The struct side is crates/goat-cli/tests/event_protos.rs.
#
# Usage: ops/ci/check-event-protos.sh     (BUF=<path> picks the buf binary)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
BUF="${BUF:-buf}"

tag=$(git tag --merged HEAD --no-contains HEAD -l 'goat-cli-v*' --sort=-v:refname |
    grep -E '^goat-cli-v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true)
if [ -z "$tag" ]; then
    echo "check-event-protos: no goat-cli-v<x.y.z> tag reachable from HEAD; check out with fetch-depth: 0" >&2
    exit 1
fi

"$BUF" build proto/events

if ! git cat-file -e "$tag:proto/events/buf.yaml" 2>/dev/null; then
    echo "check-event-protos: proto/events is new since $tag: nothing to compare"
    exit 0
fi

"$BUF" breaking proto/events --against ".git#tag=$tag,subdir=proto/events"
echo "check-event-protos: proto/events holds to $tag (buf breaking, WIRE_JSON)"
