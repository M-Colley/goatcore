---
heading: For someone deploying
title: Fixed: a founder whose core pair is named by ADR 1282 no longer stops at its first-host plays
---

The plays that run on a founder's first host alone (SPIRE, the LAN service
surface and TLS routes, the dashboard and its fences, the NetBird admin
reconcile and account baseline, the portal, grant-keyd) were limited to hosts
named `mgmt-<site>-01*`. A founder whose first core is named by ADR 1282
(`core-a-<env>-<site>-<hw>`) matched no host, and `goatbuilder standup` and
`goat-standup.sh` refused the play (GB-355; the phase-1 preflight with GB-063).
Both now find the first host by its declared role: the host of the site's
group whose inventory line declares `router_role=A`, else, where no host
declares it, the host named `mgmt-<site>-01*` as before. A founder that kept
the `mgmt-<site>-01` inventory name and declares its ADR 1282 name as
`machine_canonical_name` needs no change.
