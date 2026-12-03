---
heading: For someone deploying
title: "Fixed: join-node phase 3 explains a missing GOAT_SECRET_VAULT"
---

When `join-node` phase 3 stops because `newsite-secrets.sh` has no 1Password
vault to write a joining site's own values to, the failed phase now names
`X-SECRETS-006` and its fix: set `GOAT_SECRET_VAULT` to the vault the
goatnet's `op://` references use, then resume with `--from 3`. Before, it said
there was no known error in the output (#1813).
