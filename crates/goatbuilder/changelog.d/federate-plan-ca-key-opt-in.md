---
heading: For someone deploying
title: Fixed: federate plan no longer reads ready on an age-encrypted CA key that phase 8 will not open
---

`goatbuilder federate plan` and phase 1 now choose our CA signing key by phase 8's own rule: a key file wins, and the deployment's age-encrypted key (`ca.key.age`) counts only with the opt-in, `goat_federation_ca_key_from_age: true` in the edge group's vars or `FED_CA_KEY_FROM_AGE=1`. Without the opt-in, the `signing-ca` check is BLOCKED (GB-130) and names the opt-in, instead of passing and leaving phase 8 to refuse after phases 1 to 7 have run. (#1918)
