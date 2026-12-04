---
heading: For someone deploying
title: "Fixed: a failing severity: warn acceptance row is recorded as WARN and no longer stops the run"
---

The acceptance manifest marks a row `severity: gate` or `severity: warn`, but the
runner read every failing row as FAIL, so a `warn` row stopped standup's phase 13
and failed `goatbuilder assay`. A failing `warn` row is now recorded as WARN: it is
listed with its evidence, counted in its own column and on the GATE line, and does
not fail phase 13 or `goatbuilder assay`. A failing `gate` row still fails both.
