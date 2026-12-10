---
heading: For someone deploying
title: Changed: the run graph is drawn as lanes, forks and joins instead of a list
---

The graph `standup`, `join-node` and `teardown` print before their first step
(and in `--dry-run`) is now a lane drawing in the manner of `git log --graph`.
The phases run down a spine, one node each, named by the new `phases:` map of
`ops/goatbuilder/standup-dag.yaml` (`12  NetBird ACL + services (15 steps, 14
in waves)`). In `--mode max-speed` each leg, such as the image pull or the
relay's renewal proof, forks into a lane of its own with its step drawn in it,
and merges back before the phase that waits for it (`├─╯  pull joins before
5`). In the detailed view each step of a phase-12 wave, and of a teardown
layer, is on a lane of its own between a fork and a join, so the lanes show what
runs at once. `--mode sequential` draws the same spine in one lane, each leg a
node where it runs. No label is cut mid-word: long labels wrap within 100
columns.

`--graph-charset auto|unicode|ascii` chooses the characters. `auto`, the
default, draws ASCII when the locale is not UTF-8, NO_COLOR is set or TERM is
`dumb`. The scripts avenue (`goat-standup.sh`, `standup-dag.py --draw`) draws
the same bytes. The `--progress json` `graph` event is unchanged. (#2796)
