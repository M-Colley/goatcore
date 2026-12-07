---
heading: For someone deploying
title: "Changed: a core pair declared before its standby is refused with GB-625"
---

A site that sets `intra_site_pair: true` with no `mesh_ip_b` or no `router_role=B`
host in its inventory is refused by phase 1's config preflight. The refusal now
carries GB-625, so `goatbuilder explain GB-625` names the two ways out: set
`intra_site_pair: false` until the standby joins, or join the standby first.
