---
heading: For someone deploying
title: "Changed: standup refuses a joining site (GB-611); join-node builds its first machine and every later one"
---

A site whose group_vars say `goatnet_founder: false` joins a goatnet that already has
a founder. `goatbuilder join-node <env> --site <site> --node <first core> --class core`
builds its first machine, phases 1 to 15, and every later one. `goatbuilder standup`
and `ops/scripts/goat-standup.sh` now stop before phase 1 for such a site with GB-611
and print that command. Tutorial 2 runs `join-node` on hardware.
