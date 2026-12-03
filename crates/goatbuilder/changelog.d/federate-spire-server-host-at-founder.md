---
heading: For someone deploying
title: "Changed: a peering's SPIRE server host at a joining site is refused (GB-493)"
---
`goatbuilder federate`'s plan is BLOCKED with GB-493, and goat-peering-spire stops before any task reaches the host, when `peering_spire_server_host` names a host whose own values put it at a joining site (`goatnet_founder: false`, or `join_founder_site` set). A partner federates with the founder's SPIRE server; name a host of the founder's site.
