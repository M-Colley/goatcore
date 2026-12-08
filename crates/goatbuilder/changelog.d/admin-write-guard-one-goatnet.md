---
heading: For someone deploying
title: Fixed: one goatnet opening island write classes no longer refuses other goatnets' plays
---

The admin-write guard (`ops/ansible/tasks/assert-admin-write-host.yml`) compares `island_write_classes` and site names among the hosts that name the same hub (`goatnet_hub_site`), not across the whole inventory. An inventory that holds several goatnets can open classes at one of them while the others stay single-homed. A host that carries the classes and names a different hub is still refused. (#2915)
