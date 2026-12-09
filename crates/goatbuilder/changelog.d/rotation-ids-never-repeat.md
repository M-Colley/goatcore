---
heading: For someone deploying
title: Fixed: a key rotation started in the same second as the last one gets its own id
---

`goatbuilder federate rotate <partner> carrier`, `transport`, `ipsec-leaf`, `ipsec-ca` and `signing` named each rotation by the UTC time to the second. A second rotation of the same key started in that second took the first one's id. The roles set a key aside once per id, so it set nothing aside, made no new key and still reported the rotation done; for IPsec, the repeated id also blocked every later rotation with GB-298. Rotation ids now carry the time to the nanosecond, such as `carrier-20261208T234343123456789Z`, and an IPsec or signing id already in use takes a `-2` suffix. The stages of `rotate <partner> ca` (announce, switch, switch --and-retire, retire, gap, switch --back) get new ids the same way, so a stage started in the same second as the last one still gives phase 3 a new `rotation.json`. Rotations already under way keep the id they recorded (#2955).
