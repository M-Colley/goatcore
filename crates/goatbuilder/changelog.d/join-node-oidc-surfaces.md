---
heading: For someone deploying
title: "Added: join-node builds a joining site's isitup, consistency console, relay-health and compliance proxy"
---

When the end-state model marks `isitup`, `consistency-console`, `relay-health`
or `compliance-proxy` present on a joining site's core node, `goatbuilder
join-node` phase 13 now builds it, after the site's services and before its
admin surfaces, and no longer names it "not built yet (gate row I3)". Each
surface's OAuth2 client is written first at the goatnet's hub, under
`<surface>-<site_id>`, by the new `ops/ansible/site-oidc-client-at-hub.yml`;
the surface's play then runs on the node with its client at the hub
(`isitup_oidc_client_at_hub`, `consistency_console_oidc_client_at_hub`,
`relay_health_oidc_client_at_hub`) and writes none. The hub play writes only
an https redirect URI on the site's own names, and records the site, its zone
and the surface in the client's metadata. Phase 3 runs the hub play's checks for
each surface, check only, and requires each credential the plays read (GB-513);
the run is refused before any phase (GB-513) when the goatnet names no hub
that a group of the inventory is. Every site group names the same hub;
join-node refuses an inventory that disagrees (GB-513). Without the switches, the plays, `standup` and
`site-services.yml` run as before.
