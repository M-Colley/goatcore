---
heading: For someone deploying
title: Fixed: two machines of one router_role each check their own LUKS passphrase
---

`mgmt-host-luks.yml` checked one variable built from the site and the machine's `router_role`, so two observability machines of one site, both `router_role: C`, were refused on one shared name while their LUKS entries named per-machine variables. It now checks the passphrase each entry carries: every installer partition, and every data volume that sets `passphrase:`, must resolve to a non-empty value, and a refusal names the machine and each empty entry without printing any value. `join-node --class obs` at a joining site no longer asks for `luks_passphrase_envvar` or a `router_role` (GB-454). An entry that uses `luks_passphrase_envvar` still gets `<SITE>_<ROLE>_LUKS_PASS` when the machine does not declare the name.
