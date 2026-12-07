---
heading: For someone deploying
title: "Added: the scapegoat target type (join-node --class scapegoat)"
---

`ops/goatbuilder/targets/scapegoat.yaml` is a new target type: a small computer or
host-class machine that plays the C2 side of a sensor's link, for a sensor that sends
nothing until it is spoken to first. Its root is encrypted. Phase 13 names the release
component `scapegoat`; where the pins have no pin of it, phase 13 is a declared skip
that names the missing pin, and the machine speaks to no sensor. The type declares no
NetBird group yet, so `join-node --class scapegoat` refuses a run that reaches
enrolment at its first phase (GB-430). (#2464)
