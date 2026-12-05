---
heading: For someone deploying
title: "Fixed: a goatnet's CA can be created with the post-quantum key current age makes"
---

`age-keygen` 1.4 makes a post-quantum key (`age1pq1...`) by default. `ca-init` took
only classic keys (`age1...`), so creating a goatnet's CA failed with that key, in
`mint-site-certs.sh --mint-ca-if-missing`, `--mint-ca-only`, a goatlite's render and
a goatlite's phase 4. `ca-init` now takes either kind. The CA key's recipients must
all be the same kind: age cannot encrypt to a mix, and `ca-init` says so and names
the `age-keygen` flag that makes the other kind.
