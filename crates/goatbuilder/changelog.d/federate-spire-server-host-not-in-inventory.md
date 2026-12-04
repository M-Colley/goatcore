---
heading: For someone deploying
title: "Changed: a peering's SPIRE server host that is not in the inventory blocks the plan (GB-493)"
---

`goatbuilder federate`'s plan is BLOCKED with GB-493 when `peering_spire_server_host` names a host that is not in the peering's inventory (`inventory/peering-edges.ini` and the per-peering files), as goat-peering-spire already refuses it: whether that host is at the founder's site cannot be read. Add it to the inventory, or name the host of the founder's site that runs its SPIRE server.
