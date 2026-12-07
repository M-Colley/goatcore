---
heading: For someone deploying
title: Added: a running line for each step that runs at the same time as others
---

The observability legs, the image pull, phase 12's waves and the relay renewal
proof each print their own running line while they run, named by the step and
showing the task its log last named. On a terminal the running steps are one
block, one line each in the order they started, redrawn in place; in a pipe or
a log each prints its own `running` line every 30 seconds; with `--progress
json` each is a `step-running` event whose `node` names the step (#2655).
