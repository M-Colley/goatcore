---
heading: For someone deploying
title: "Changed: a run names a partner package that waits unconfirmed"
---

When a package of the partner's waits at `<work>/theirs.incoming.json` and
no one has confirmed it, a run of `goatbuilder federate <partner>` that
carries on from the confirmed package (resumed past phase 5, or started after
it) still places nothing, and now says so once: a warning row names the
waiting package's digest and the flag that confirms it,
`--accept-partner-package <digest>`. A run that reaches phase 14 with the
package still waiting says it again at the end: in phase 14's summary and as
the run's last row.
