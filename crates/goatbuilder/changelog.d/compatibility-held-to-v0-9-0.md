---
heading: For someone contributing
title: Changed: the compatibility check is held to goatbuilder/v0.9.0
---

`ops/ci/check-goatbuilder-compat.sh` now compares each build with
`goatbuilder/v0.9.0`, the last published release: its command surface and its
kept `-o json` documents, including one for `image`, the verb v0.9.0 added.
The configuration files of v0.8.0 and v0.9.0 are kept for gate row A2 with the
outcome each release's published binary gives them. `test_compat.py` now refuses a
baseline older than the newest release the upgrade tests pin
(`crates/goatbuilder/tests/upgrade/releases.sha256`). (#1646)
