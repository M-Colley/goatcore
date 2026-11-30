---
heading: For someone contributing
title: Changed: the upgrade tests run from goatbuilder/v0.8.0 and v0.9.0
---

The upgrade tests' list pins the four published binaries of v0.8.0 and v0.9.0
(`crates/goatbuilder/tests/upgrade/releases.sha256`), and v0.9.0's published
`SHA256SUMS` and `SHA256SUMS.cosign-bundle`
(`crates/goatbuilder/tests/upgrade/signatures.sha256`), so gate rows E1 to E3
run from the last published 0.x release. A new test,
`the_pins_trail_the_changelog_by_at_most_the_release_being_cut`, fails when the
changelog names a release older than the newest and the list does not pin it.
