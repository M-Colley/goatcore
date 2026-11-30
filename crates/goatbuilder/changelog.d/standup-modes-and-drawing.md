---
heading: For someone deploying
title: Changed: standup runs in a sequential or maximum-speed mode, and draws its graph before the first step
---

`goatbuilder standup` and `goat-standup.sh` take `--mode sequential` (the default for now: one step at a time, the observability host and the image pull joined where each starts) or `--mode max-speed` (the observability host and the image pull beside the phases, phase 12 in waves). `--parallel` is kept for one release as `--mode max-speed`. A default run is slower than before until the default becomes maximum speed, once the founder VM harness passes three runs in a row in that mode. `goatbuilder standup` draws the run's graph before its first step: `--graph main` (one line per phase, the legs and where they join; a run's default) or `--graph detailed` (every step, and which run together; `--dry-run`'s default).
