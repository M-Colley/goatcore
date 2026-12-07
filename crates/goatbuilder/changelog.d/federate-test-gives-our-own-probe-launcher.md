---
heading: For someone deploying
title: Fixed: in a bilateral session, federate test gives phase 14 our own probe launcher
---

In an acceptance session (`goatbuilder federate test --bilateral`, or
`FED_ACCEPTANCE_SESSION`), phase 14 now starts with our own probe launcher,
`FED_PROBE_LAUNCHER_OURS=ops/federation/standup/probe-identities.sh`, and the
values it and `probe-launcher.sh` read, derived from the deployment: the
agreement, our outward leaf and the partner's CA certificate in the working
directory, our edge host (`hosts.edge`, else the edge group's inventory host)
and its address, the partner's link address phase 9 rendered, our edge's
`goat_zenoh_edge_image`, and our CA's issued-certificates record beside its
state. Before, nothing set the launcher, so the partner's refusal rows stayed
BLOCKED and the combined verdict stayed open. The partner's core's name is
declared as `goat_federation_partner_core_cn` in the edge group's group_vars.
A value that cannot be derived stops phase 14 before it starts, with GB-623
naming it. `probe-launcher.sh` takes the image as `FED_PL_IMAGE`, so a pins
file whose image carries `{{ ghcr_org }}` is no longer needed. A launcher or
probe the operator gives is left as it is (#2673).
