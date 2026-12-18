---
heading: For someone deploying
title: "Fixed: join-node requires the founder's NetBird API token before the node changes"
---

On a goatnet that names a hub (`goatnet_hub_site`), `goatbuilder join-node` of a joining site's core node runs the hub-directive applier at the founder in phase 13, which writes `<FOUNDER>_NB_API_TOKEN` there for the hub's `netbird_push` directives. A join without that token used to reach this step and, at best, stop later at the mesh DNS step. Phase 3 now requires the token (GB-695), and join-node refuses before any phase (GB-478), with `--from 13` too, when the play would get it empty. A goatnet that names no hub needs no token for this step. (#3542)
