---
heading: For someone deploying
title: Added: goatnet_name, so the admin-write guard groups hosts by goatnet
---

A goatnet can declare `goatnet_name` in its group_vars, beside `goatnet_hub_site`. The admin-write guard (`ops/ansible/tasks/assert-admin-write-host.yml`) then compares `island_write_classes`, site names and the hub among the hosts that carry that name. Two named goatnets in one inventory can both open island write classes; a host of a named goatnet that names a different hub is refused whether or not it carries a class; and a hub named by hosts of two goatnets is refused once a class is open there. Hosts with no `goatnet_name` are grouped by the hub they name, as before. `host-net-publish` reports under `goatnet_name` unless `host_net_goatnet` is set. (#3054)
