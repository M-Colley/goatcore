---
heading: For someone deploying
title: Fixed: a site can be added while a peer site other than the founder is down
---

`join-node` and a joiner's `standup` no longer stop when a peer site other than the founder does not answer over SSH. In phase 0 such a peer is named on a `goatbuilder-owed:` line instead of being refused with GB-506. The Spock wiring (`site-bootstrap.yml` Phase 7B, `spock-mesh-wire.yml`) wires the peers that answer and names each one that did not, with the three runs that wire it once it is back. The peer-side mirror and drift-watch steps on that peer end as owed. If the founder does not answer, the run is still refused, and so is a joiner none of whose peers answers. (#2831)
