---
heading: For someone deploying
title: "Changed: join-node runs an obs node's baseline plays once per run"
---

`goatbuilder join-node --class obs` no longer runs the host baseline (and, where
the node declares disk encryption, the site cache client and the encryption plays)
a second time in phase 13 when phase 5 of the same run has already run them on the
node with the same values. Phase 13's baseline row runs the rest of its plays
(`tang-server.yml`) and names what it left out. A run that starts after phase 5
runs the whole row, as before.
