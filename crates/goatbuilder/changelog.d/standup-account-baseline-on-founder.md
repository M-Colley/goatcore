---
heading: For someone deploying
title: "Fixed: phase 12 runs again on a founder after a node of its own site joined"
---

Phase 12's NetBird account baseline writes the NetBird store, which only the
founder holds. It ran on every host of the site's group, so after `join-node`
added a node to the founder's own site, a rerun of phase 12 failed on that node
with X-ANSIBLE-004 ("No such container: postgres-a"). It now runs on the
founder alone (`--limit 'mgmt-<site>-01*'`), with the same GB-355 check as the other
plays limited to the founder, in `goatbuilder standup` and `goat-standup.sh`.
