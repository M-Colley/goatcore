---
heading: For someone deploying
title: Added: a stand-up records the machine it runs from and where each step's start-up goes
---

`goatbuilder standup` and `goat-standup.sh` write the controller's cores, load averages and free memory as the first row of the timings file, show it, and warn when the one-minute load is above 75% of the cores or less than 1024 MB of memory is free. Each step keeps a start-up trace under `<state dir>/standup-<site>-startup/`: the time it passed each layer before its first task, names and times only, in files of mode 0600. `ops/goatbuilder/speed/startup-split.py` reads a run's traces back.
