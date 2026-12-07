---
heading: For someone deploying
title: Fixed: the partner's SPIRE bundle refresh reaches our bundle endpoint
---

The edge's inbound SPIRE forward (phase 13) sent the partner's bundle fetch to
port 8443 on our core, the link's bundle port, where nothing listens: roles/spire
publishes the bundle endpoint on `spire_federation_bundle_host_port` (8444). The
fetch ended in EOF and phase 14's SPIRE rows failed. The forward now targets
`peering_spire_server_bundle_port`, which defaults to
`spire_federation_bundle_host_port`, and the core's host firewall rule
`spire-bundle` admits that port (#2634).
