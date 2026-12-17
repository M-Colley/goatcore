---
heading: For someone deploying
title: "Changed: join-node adds a goatrope machine to TAP"
---

`join-node --class goatrope` was refused at its first phase (GB-430), because
the type declared no NetBird group. Its type file now declares `TAP`, the
network tap's group (ADR 1298), so phase 10 mints the machine's key with
`<SITE>-TAP` alone. A goatrope machine may declare `TAP` only while it declares
no relay (GB-605). The run is refused before the machine changes (GB-431)
unless the site's taxonomy has `TAP` and a rule of its rule intents lets
PLATFORM-ADMIN reach it on SSH. (#2532)
