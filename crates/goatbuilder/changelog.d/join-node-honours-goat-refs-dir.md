---
heading: For someone deploying
title: "Fixed: join-node phase 3 reads secret references from GOAT_REFS_DIR"
---

`join-node` phase 3 now reads and writes a joining site's secret references in
the directory `GOAT_REFS_DIR` names, when it is set, as `with-secrets` does.
Before, it read only the checkout's `.envrc.local.d`, so a run that resolved
under `with-secrets` was refused with GB-352 (#1816).
