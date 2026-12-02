---
heading: For someone deploying
title: "Changed: join-node refuses a joining site whose SPIRE trust domain would be the founder's (GB-464)"
---

Every site runs its own SPIRE trust domain (ADR 1164). Before any phase, `join-node` at a joining site's core node now resolves the trust domain the spire role would use there (`spire_trust_domain` from the site's group_vars, else from `group_vars/all`, else `<site_id>.<site_dns_zone>`) and refuses with GB-464 when it equals the founder's: a name set once for the whole goatnet, or the founder's name copied into the joining site's group. A name each site derives, or pins in its own group_vars, passes. The id console's mTLS allow-list, the onboarding runner's expected console id and the two spiffe-helper configs now fall back to the same `<site_id>.<site_dns_zone>` when no `spire_trust_domain` is set, not to a fixed name or an empty one.
