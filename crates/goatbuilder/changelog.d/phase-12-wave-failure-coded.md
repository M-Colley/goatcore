---
heading: For someone deploying
title: "Changed: a failed phase-12 wave step prints GB-331 on its failed row"
---

`standup --parallel` stops on a phase-12 step that fails in its wave with the
row `!! Phase 12 FAILED: <step> (wave N of M) (GB-331)`, as the failed row of
any other standup phase prints GB-331. It printed no code before, so a log of
that run held an error without one. The exit is unchanged.
