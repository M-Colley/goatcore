---
heading: For someone deploying
title: "Fixed: teardown clears a stored service-identity token its control plane no longer authenticates"
---

`goatbuilder teardown` and `ops/scripts/goat-teardown.sh` now walk the
service-identity mint of standup phase 12, under `--services` too. Each stored
token is listed as live, stale or not verified against the standing control
plane. A stale one (rejected while the bootstrap token works, and its service
user holds no token there) is cleared where the mint wrote it: the value
store's entry, or the reference or export the mint appended to
`.envrc.local.d`. A 1Password item, the bootstrap token and any line the mint
did not write are never touched. A copy that cannot be cleared fails the step
(GB-447). A live token stays with the NetBird account, which a teardown keeps.

`--mint` over a stale token in a value store (env-file, sops, git-crypt) now
stores the new token. Before, the store kept the old value and the next run
failed with GB-445.
