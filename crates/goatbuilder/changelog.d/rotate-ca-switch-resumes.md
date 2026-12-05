---
heading: For someone deploying
title: "Changed: rotate <partner> ca switch resumes until its phase 8 passes"
---

`goatbuilder federate rotate <partner> ca switch` run again after a switch
whose phase 8 has not passed since it was recorded resumes that switch: the
CA rotation record keeps its id and time, and phase 8 re-issues our leaves
under our next CA. Until phase 8 passes, the command a stopped or failed run
names to carry on is the same `rotate <partner> ca switch`. Once phase 8 has
passed, switch is refused and the plain run carries on.
