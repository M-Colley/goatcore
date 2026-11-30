---
heading: For someone contributing
title: Added: the upgrade tests run against a published release candidate
---

With `GOATBUILDER_CANDIDATE` naming a directory that holds a release's
published binary, `SHA256SUMS` and `SHA256SUMS.cosign-bundle`, the tests of
gate rows E1 to E4 run that binary in place of cargo's build, from every
pinned release older than it. `ops/goatbuilder/upgrade-candidate.sh <version>
--out <dir>` downloads and checks a candidate, verifies its signature with the
newest pinned release's verifier, runs the four tests and prints one verdict
line. The upgrade tests' list also pins v0.8.0's published `SHA256SUMS` and
bundle.
