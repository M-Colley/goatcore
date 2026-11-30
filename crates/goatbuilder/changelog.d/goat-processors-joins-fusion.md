---
heading: For someone deploying
title: "Changed: join-node adds a goat-processors machine to its account's FUSION group"
---

`join-node --class goat-processors` was refused at phase 10 (GB-430). Its type
file now declares `mesh_groups: [FUSION]` (ADR 1275 2d), so phase 10 mints the
machine's key with the account's FUSION group and no other. The run is refused
before the machine changes (GB-431) unless the site's taxonomy has FUSION and a
rule of its rule intents lets PLATFORM-ADMIN reach FUSION on SSH, which is how
join-node finishes the machine in phases 11 to 14. Only the goat-processors type
may declare FUSION.
