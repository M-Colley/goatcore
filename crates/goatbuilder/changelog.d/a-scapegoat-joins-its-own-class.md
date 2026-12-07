---
heading: For someone deploying
title: "Added: a scapegoat machine joins SCAPEGOAT alone, a class never delegable (ADR 1300)"
---

`join-node --class scapegoat` now mints the machine's setup key with its account's
`SCAPEGOAT` group alone, where before the run was refused at its first phase (GB-430).
The class has the vendor gateway's shape (ADR 1300): its rules, which each deployment's
intents carry, let it reach the core router's fabric port and the mesh nameserver, and
let only `PLATFORM-ADMIN` reach it, on tcp 22. Only the scapegoat
type may declare it. A site whose taxonomy lacks the group, or whose rule intents give
`PLATFORM-ADMIN` no one-way SSH rule to it, refuses the run before the machine changes
(GB-431). The public `zagros` taxonomy lists the class with no rules. (#2485)
