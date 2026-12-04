---
heading: For someone deploying
title: New: join-node phase 0 checks the goatnet is ready to take the node before anything changes
---

`join-node` now runs phase 0 before phase 1. It changes nothing on any host, takes seconds, and reads what a run would otherwise stop on partway through phase 13: every secret the Spock and front-door plays look up, each existing peer site's replicator password included (GB-501); a core pair's streaming application names (GB-502); the router leaf's declared mesh addresses (GB-503); free replication slots and origin states on every existing Spock site (GB-504); dead replication state there, lost slots and subscriptions from retired sites (GB-505); whether each of those sites can be read at all (GB-506); free disk on this machine (GB-507); router endpoints declared on every site the new router dials (GB-508); and a joining site that takes fabric-health's identity from SPIRE (GB-509). Each problem is one line with its code and the exact fix. Phases 1 to 15 keep their numbers; `--from 1` skips phase 0.
