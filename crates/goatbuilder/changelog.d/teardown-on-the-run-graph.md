---
heading: For someone deploying
title: Added: teardown --mode and --graph, on the stand-up's graph reversed
---

`goatbuilder teardown` now walks the stand-up's graph with every edge
reversed: a step comes down only after every step that needed it. It draws
that graph before its first stop and in `--dry-run` (`--graph main|detailed`).
`--mode sequential`, the default, keeps the reverse of the stand-up's order;
`--mode max-speed` takes down side by side every stop that nothing still
needs, such as phase 12's independent services, each with its own log. A stop
that fails lets the others beside it finish, and no later stop starts (#2657).
