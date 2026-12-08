---
heading: For someone contributing
title: Changed: the partition drill runs on a standing goatnet without the lab administrator
---

`ops/e2e/partition-drill.py run` and `teardown` take the six seed arguments together or not at all. Given none, as on a goatnet the VM harness did not build, teardown runs no tool and records `not needed`, so a drill whose steps all pass exits 0. Given only some, both commands refuse before writing a record. (#2911)
