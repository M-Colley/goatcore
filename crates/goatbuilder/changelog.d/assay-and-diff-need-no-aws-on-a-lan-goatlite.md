---
heading: For someone deploying
title: Fixed: assay and diff on a LAN goatlite no longer ask aws-vault, and a failing assay row says what failed
---

`goatbuilder assay` and `goatbuilder diff` on a goatlite without `lite.internet`, or on a
project that declares `deploy.cloud: none`, failed `deploy-ledgers-match-main` whenever
`aws-vault` was installed on the laptop: their Ansible calls went through
`ops/scripts/with-aws`, which picks aws-vault when `GOAT_AWS_MODE` is unset. Every Ansible
call goatbuilder makes for such a checkout now sets `GOAT_AWS_MODE=none`, as the standup's
plays already did; a `GOAT_AWS_MODE` you set yourself is kept. A failing `goat-cli`
acceptance row now shows the verb's first `FAIL` line, and the assay prints a FAIL or WARN
row's text whole instead of cutting it at 90 characters (#2668).
