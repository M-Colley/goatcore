---
heading: For someone contributing
title: "Changed: the compatibility check keeps doctor's document"
---

`ops/ci/check-goatbuilder-compat.sh` now keeps the `-o json` document of
`goatbuilder doctor`, recorded from goatbuilder/v0.18.10. doctor's rows depend
on the machine, so its document is marked `machine_dependent:`: its exit code
is not compared, and in each list only the fields every row carried are held.
The README says how to record it so it names no person's paths.
