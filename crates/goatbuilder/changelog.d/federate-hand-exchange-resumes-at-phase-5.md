---
heading: For someone deploying
title: Changed: the federate plan says to run phase 5 again after the packages are exchanged
---

`goatbuilder federate <partner> --dry-run` ended by saying to resume with
`--from 6` after phase 5. After a hand exchange, `--from 6` cannot record
phase 5 as done, because the files you placed change what phase 5 read. The
plan now says to run the same command again once the partner's package is in
place, at a terminal or with `--partner-key` and `--partner-ca-fingerprint`,
and the run carries on from phase 5. At that stop `goatbuilder federate status`
names the same step, `--from 5` with those two flags, where it named `--from 6`.
The federation procedure
(`docs/operations/federation-between-two-standing-goatnets.md`) says the same
for the hand exchange, and says that `federate status` still shows phase 14
failed after an acceptance session that `combine` passed. (#2836)
