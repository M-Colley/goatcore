---
heading: For someone deploying
title: "Fixed: rolling back a release component touches only the groups that pin it"
---

`goatbuilder rollback <component>` and `rollback.sh` for a release component
used to run on every member group of the goatnet, so a group that never had
the component failed the rollback when it could not be reached or had no
ledger. Both now skip a member group whose `pins.yml` has no pin of the
component, and say so, as `deploy` does.
