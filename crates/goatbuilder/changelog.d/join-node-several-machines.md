---
heading: For someone deploying
title: Added: join-node --and joins several machines of a site in one run
---

`goatbuilder join-node <env> --site <site> --class <class> --node <node> --address <address> --and <node>=<address> ...` joins several machines of one site and class in one run. `--mode sequential` joins them one after another; `--mode max-speed` joins them side by side, each machine a leg with its own log under the state directory, and runs phase 10 (the site's mesh account and the checkout's mesh inventory) and a core machine's phase 13 (the founder's replication set) for one machine at a time. A machine that fails stops there; the others go on, and the run names each failed machine, its phase and its log.
