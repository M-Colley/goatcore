---
heading: For someone deploying
title: Added: join-node takes --mode and --graph, and draws its graph before the first step
---

`goatbuilder join-node` takes `--mode sequential|max-speed` and `--graph main|detailed` as `standup` does, and draws the run's graph before its first step (`--dry-run` draws every step). Its graph, `ops/goatbuilder/join-node-dag.yaml`, is a chain of its 15 phases until each edge is proved removable, so both modes run today's order, and the drawing says so.
