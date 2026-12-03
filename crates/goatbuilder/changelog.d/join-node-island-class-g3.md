---
heading: For someone deploying
title: Added: a write class opens only once its gate G3 has passed (GB-475)
---

When `island_write_classes` lists a class that
`ops/ansible/files/island-write-class-g3.json` does not record as passed,
join-node refuses before any phase with GB-475, and the admin-write guard
refuses the admin surfaces, for `island_write_classes` and each surface's own
class list, in every play that includes it; the portal, id console and
onboard-runner roles refuse the same in every play that runs them, and
their env templates never render such a class. `ops/ci/island-g3-record.py` computes the record
per class from the write inventory and the partition harness; `--explain`
lists what holds each class back. The guard also refuses a surface's own class
list set apart from `island_write_classes`. No class passes today.
