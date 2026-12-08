---
heading: For someone contributing
title: Added: phone-node-h8.py keeps the record of a phone node's seven days
---

`ops/scripts/phone-node-h8.py` runs the steps of gate row H8's week from the operator's computer: `day` (the VM's integrity checks over the mesh, the node's `status` rows and each site's slot readings), `slots`, `reboot` and `summary`. `summary` gives each site's WAL rate, the phone's off-time budget, and whether the row is met as written. (#2858)
