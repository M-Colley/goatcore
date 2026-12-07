---
heading: For someone deploying
title: Fixed: phase 10 on a goat-zenoh role core writes the partner's whole peering entry, so data crosses
---

On a core deployed by the goat-zenoh role (every goatlite core), phase 10's
admission wrote only `sovereign` and `cn` into the partner's
`zenoh_sovereign_peerings` entry. The role then rendered only the partner's
two write rules: the partner could not read our wire names, our outbound
republisher had no subject, and phase 14's round trip got no reply. Admission now
also writes `release_key_exprs`, `release_interest_key_exprs`,
`republisher_cn` and `republisher_release_key_exprs`, read from the
agreement's access-control fragment. The review shows the read rules and the
republisher's subject it binds, and a field the fragment no longer grants
is taken out of the entry (#2677).
