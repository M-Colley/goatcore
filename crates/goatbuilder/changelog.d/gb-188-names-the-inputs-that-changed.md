---
heading: For someone deploying
title: "Fixed: GB-188 names the inputs that changed, and a stop's carry-on command takes --yes without a terminal"
---

When `goatbuilder federate deploy` refuses with GB-188 because the plan's
inputs changed, it now names each input, with what the plan read and what it
reads now (for example a variable such as `DOCKER_HOST` set in one shell and
not the other). Before, it said only "inputs changed since the plan", and the
way out was a new plan. The command that carries on after a stop for a step by
hand (such as `deploy --no-confirm` at phase 10, then `--from 11`) now carries
`--yes` when the run had no terminal.
(#2767)
