# X-SECRETS-006: no 1Password vault is named for a site's new secrets

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-SECRETS-006` is an error of `newsite-secrets.sh` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-SECRETS-006` or `goatbuilder explain X-SECRETS-006`.

## What it means

newsite-secrets.sh mints a site's own values and, under the 1password store, writes them to one item in a 1Password vault. It never picks a vault itself: GOAT_SECRET_VAULT, or --vault when it is run by hand, names it. Neither was set, so nothing was minted or written. join-node's phase 3 runs it for a joining site's own values (through join-site-secrets.py), so the phase stops there too, saying newsite-secrets.sh did not mint the site's own values.

## Why it happens

- GOAT_SECRET_VAULT is not set in the environment join-node or newsite-secrets.sh runs in

## What to do

One line per step or alternative:

```text
set GOAT_SECRET_VAULT to the vault the goatnet's op:// references use, then run again (join-node: resume with --from 3)
or, running it by hand: ops/scripts/newsite-secrets.sh <site> --vault <vault>
```

## Read more

- [`docs/design/join-node-site-secrets.md`](../../../docs/design/join-node-site-secrets.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`newsite-secrets.sh` exits with 1.
