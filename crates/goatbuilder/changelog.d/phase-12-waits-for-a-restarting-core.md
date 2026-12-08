---
heading: For someone deploying
title: "Fixed: phase 12 waits for a core router that is still starting before it judges the edge's link"
---

Phase 12 restarts our core router together with the edge, and a core router
listens only after it has loaded its storages: about a minute on a goatlite
core with a thousand of them. The edge role's check that the edge reached our
core read once, 8 s after the restart, and refused with F-474, which sent the
reader to the edge's trust configuration. The check now waits, up to
`goat_zenoh_edge_inward_wait_seconds` (300 s), for our core to answer a TLS
handshake on its port, then gives the edge 8 s to dial it. It counts only a
connection the edge opened, and a core that never answered is refused as such,
apart from the F-474 refusal. `goatbuilder federate allocate` renders the core
endpoint with no `#root_ca_certificate_file=` override when the group_vars set
`goat_zenoh_edge_trust_mode: bundle`. (#2740)
