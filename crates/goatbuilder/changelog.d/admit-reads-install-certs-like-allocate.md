---
heading: For someone deploying
title: "Fixed: phase 10 reads goat_zenoh_edge_install_certs from peering_edges and all, as allocate does"
---

`goat_zenoh_edge_install_certs: true` set in `group_vars/peering_edges/` or `group_vars/all/` was
honoured by `allocate` and phase 12 but not by phase 10, which read only the edge group's own
group_vars and refused with GB-194 ("nothing says where their CA goes for the edge router"). Phase 10
now reads the switch through the same function as the others: the edge group, else `peering_edges`,
else `all`. GB-275, phase 12's refusal when the edge is another machine, now names where to set
the switch: a hand-written file under `ops/ansible/group_vars/<edge_group>/`, or under
`peering_edges/` or `all/`; goatbuilder does not read it from a site group's group_vars. (#2667)
