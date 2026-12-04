---
heading: For someone deploying
title: "Added: --progress json carries the run's graph as one graph event"
---

Under `--progress json`, `goatbuilder standup` and `goatbuilder join-node` now
emit one `graph` event after `run-start` and before the first step. It carries
`mode`, `nodes` (each with `id`, `phase`, `label`, `leg` and `serial`) and
`edges` (pairs of node ids, in the order the run keeps). A stand-up's node ids
are those of `ops/goatbuilder/standup-dag.yaml`. In maximum speed, phase 12's
waves and the legs show as the run starts and joins them; a sequential run is
one chain. `join-node` has one node per phase (`phase-<n>`), chained in both
modes. The drawing for a person is unchanged.
