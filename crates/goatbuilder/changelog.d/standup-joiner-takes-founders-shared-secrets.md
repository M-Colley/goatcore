---
heading: For someone deploying
title: "Fixed: standup at a joining site takes the shared secrets from the founder"
---

`goatbuilder standup` at a site that declares `goatnet_founder: false` ran
`newsite-secrets.sh` in phase 3, which mints new values for the names every site
of a goatnet must share: NetBird's datastore key, the replicator's password, the
Kratos cipher and Ory's network id among them. Phase 3 at a joining site now runs
the step `join-node` runs there, `join-site-secrets.py <site> --founder <founder>`:
the shared values are taken from the founder's and compared with them by digest,
only the site's own are minted, and a value the joiner already holds is never
overwritten (GB-353). A joining site that names no `join_founder_site` is refused
before anything is planned (GB-250).
