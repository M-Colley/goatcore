---
heading: For someone deploying
title: "Changed: join-node adds a first-bite machine to FIRST-BITE"
---

`join-node --class first-bite` was refused at phase 10 (GB-430). Its type file
now declares its own node class (ADR 1284), so phase 10 mints the machine's key
with `FIRST-BITE` alone. The class is not delegable, and only the first-bite
type may declare it. The run is refused before the machine changes (GB-431)
unless the site's taxonomy has the class and a rule of its rule intents lets
PLATFORM-ADMIN reach it on SSH. The public `zagros` taxonomy lists the class
with no rules, so a site supplies the rules in its own intents.
