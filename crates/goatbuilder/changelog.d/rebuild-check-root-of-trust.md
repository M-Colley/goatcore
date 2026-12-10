---
heading: For someone deploying
title: Added: goatbuilder rebuild-check, the root-of-trust check before an eviction rebuild
---

`goatbuilder rebuild-check <env> --mode eviction --release-dir <dir> --version <version> --bundle <bundle>` checks the six points an eviction rebuild takes its trust from (ADR 1319 decision 8) and reports each as PASS, FAIL or NOT BUILT: the release (verified from its offline bundle, as `update verify-release --bundle` does), images, configuration commits, the approvers' keys (each key on `goatnet_rebuild_approvers` must be a FIDO2 hardware key), the offline CA and the administrative workstation. It exits 0 only when every row passes; otherwise it refuses with GB-673 and names each row. The images, configuration-commit, offline-CA and workstation rows, and the history half of the approvers row, are not built yet, so the check refuses today. `--json` prints one canonical `goat-root-of-trust/v1` object for the import's validation record. `--mode hygiene` needs no check and exits 0. Design: `docs/design/phoenix-root-of-trust.md`. The verb changes nothing.
