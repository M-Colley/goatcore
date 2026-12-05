---
heading: For someone deploying
title: "Added: rotate <partner> ca switch --back puts the old leaves back until phase 14 passes"
---

A switch keeps the leaves it replaced, owner-only, at
`<work>/pki/.switch-previous` until phase 14 passes; a resumed switch that
mints again keeps the leaves the first mint replaced, and a fresh switch removes
any leaves still kept before it starts. Before then, `goatbuilder
federate rotate <partner> ca switch --back` puts them back by rename, records
the rotation as switched back, and runs phases 8 to 14 with our leaves checked
under the current CA again; the partner still trusts both CAs. Once phase 14 has
passed after a switch, the kept leaves are removed and there is no way back.
