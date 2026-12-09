---
heading: For someone deploying
title: Changed: a site other than the hub's first peer joins only after the hub admits it
---

The hub's operator runs `goatbuilder admit-site <env> --site <node> --reason '<why>' --expires <time with its offset> --ack <name>`, which writes an `admit_site` directive at the hub through `ops/ansible/admit-site.yml`. Before either side of a join creates a Spock subscription, the join check reads the hub's authorization for the joining site; a site not admitted is refused with GB-646, which prints the hub's command, and `join-node` phase 0 makes the same check before anything changes. A severed site rejoins only after a `restore_site`. The hub's first join passes unchecked, and `join-node` phase 13 installs the hub-directive applier at the founder after its mirror (ADR 1205 D9, ADR 1309) (#2894).
