---
heading: For someone deploying
title: "Fixed: deploy without a terminal names the admission digest it needs (GB-630)"
---

`goatbuilder federate deploy <partner> --yes --approve-plan <hash>` without
`--approve-admission` used to stop phase 10 as a step by hand and exit 0,
printing no summary and no digest. It now prints what our core would admit,
writes the same summary to `<work>/admission/review.md`, and refuses with
GB-630 (exit 1), naming the digest and the command that carries on:
`deploy <partner> --approve-plan <hash> --approve-admission <digest> --yes`.
Nothing on the core changes. `--no-confirm` keeps the admission by hand. The
runbook's commands without a terminal now carry `--yes` on `deploy` and `test`.
(#2755)
