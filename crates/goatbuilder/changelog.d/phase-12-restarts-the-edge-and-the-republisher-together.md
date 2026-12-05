---
heading: For someone deploying
title: "Changed: phase 12 restarts the edge router and the republisher together"
---

When a federation stage changes the files of both the edge router and the republisher, phase 12
used to restart the edge at the end of its play and the republisher about 15 s later, at the end
of its own: two gaps in the flow. With one driver, both plays now record the restart they owe,
and the republisher's run ends by restarting both in one task, on the edge and core hosts at
once. A run that fails before that keeps the restart owed for the next run. With two drivers,
each half restarts its own stack as before.
