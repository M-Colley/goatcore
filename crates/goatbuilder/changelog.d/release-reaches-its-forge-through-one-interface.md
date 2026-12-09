---
heading: For someone contributing
title: Changed: release, fastlane and doctor reach the forge through one interface
---

`goatbuilder release`, `goatbuilder fastlane` and `goatbuilder doctor` now reach
the code-hosting service through `forge::Forge` (`crates/goatbuilder/src/forge.rs`,
ADR 1308). `github` is its only value and makes the same `gh` and
`ops/scripts/pr-land.sh` calls as before, so nothing changes for a checkout
that declares no forge. `repo.forge` in `goatbuilder.yaml` chooses the value;
any value other than `github` is refused with GB-650 before anything is read
or changed, and `doctor` shows it as its `forge` row (#2913).
