---
heading: For someone deploying
title: "Added: a skipped or stopped step says so, with why"
---

A step the plan holds that does not run now prints its heading and
`skipped: <why>`: `deploy`'s verify step for a group it skips, and a
`federate` phase unchanged since it passed. A step that ends the run on purpose,
the operator step of `standup` and `federate`, prints its heading and
`stopped: <why>`. Under `--progress json` each ends with a `step-finish` whose
`result` is `skipped` or `stopped`, with the reason in `why` and no `exit`; a
`stopped` step is not the step that failed the run.
