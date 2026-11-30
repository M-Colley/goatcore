---
heading: For someone deploying
title: "Changed: join-node enrols a federation-boundary machine with no group and waits for its PEERING-EDGE placement"
---

`join-node --class federation-boundary` was refused at phases 1 and 10 (GB-430),
at a joining site and at the founder's own site. Its type file now declares
`PEERING-EDGE`, the federation edge router's class (ADR 1219), which the site's
membership declaration places and no setup key carries. Phase 10 enrols the
machine with a key that carries no group, then waits until the declaration has
put it in `PEERING-EDGE` alone, and stops with GB-456 if it has not. Before any
key, the site's taxonomy must have the class and a rule of its rule intents must
let PLATFORM-ADMIN reach it on SSH (GB-431). The public `zagros` taxonomy lists
the class with no rules.
