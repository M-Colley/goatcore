---
heading: For someone deploying
title: "Added: rotate <partner> ca <stage> --dry-run prints the stage's plan"
---

`goatbuilder federate rotate <partner> ca <stage> --dry-run`, and the same
command under `--mock`, checks the stage's preconditions and prints what the
stage would do: the record it would write, the files it would place and the
phases it would run. It reads nothing from a host, checks no CA key and writes
nothing; the CA rotation record and the working folder are unchanged.
