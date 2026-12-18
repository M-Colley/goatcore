---
heading: For someone deploying
title: Changed: join-node opens an island write class only on the files its G3 record was measured at
---

The gate G3 record (`ops/ansible/files/island-write-class-g3.json`) names `measured_at`, the commit on main its partition harness runs ran at. `goatbuilder join-node` now refuses a class listed in `island_write_classes` with GB-475 unless the record passes it and the files that decide a partition harness run are, in the checkout's working tree, the same as at `measured_at`: the paths the `partition-harness.yml` pull_request filter names (at `measured_at` and in the checkout), that workflow and `ops/ci/island-g3-record.py`. Committed, uncommitted and new untracked files count. The refusal says why and names the first 10 changed files. A checkout with no git history, one that does not hold `measured_at`, and a record whose `measured_at` is null open no class. Deploy from `measured_at`, or from a later commit whose deciding files are unchanged.
