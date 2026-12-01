---
heading: For someone deploying
title: "Changed: standup runs in maximum-speed mode unless told otherwise"
---

`goatbuilder standup` and `goat-standup.sh` now run as `--mode max-speed` when
no mode is given: the observability host and the image pull beside the phases,
and phase 12 in waves. `--mode sequential` still runs one step at a time, the
way to follow a run or find what went wrong. `join-node` keeps sequential as its
default.
