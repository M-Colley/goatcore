---
heading: For someone deploying
title: "Changed: join-node adds a simple-boundary machine to SIMPLE-BOUNDARY and a network tap to TAP"
---

`join-node --class simple-boundary` and `--class network-tap` were refused at
phase 10 (GB-430). Their type files now declare their own node classes (ADR
1275 2a and 2b), so phase 10 mints each machine's key with that class alone:
`SIMPLE-BOUNDARY` or `TAP`. Neither class is delegable, and only its own type
may declare it. The run is refused before the machine changes (GB-431) unless
the site's taxonomy has the class and a rule of its rule intents lets
PLATFORM-ADMIN reach it on SSH. The public `zagros` taxonomy lists both classes
with no rules, so a site supplies the rules in its own intents.
