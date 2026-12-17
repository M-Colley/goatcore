# X-CONSOLE-001: the offboard is recorded, but some of the person's operator keys could not be revoked

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-CONSOLE-001` is an error of `goat-id-console` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-CONSOLE-001` or `goatbuilder explain X-CONSOLE-001`.

## What it means

The identity console answered HTTP 500 offboard_keys_open: the onboarding request is recorded as offboarded, and at least one of the person's operator keys could not be revoked, so a remaining key may still work. The cause is in the console's log only.

## Why it happens

- the console's database refused or lost the write that revokes a key
- the console could not remove a key from its operator key directory

## What to do

One line per step or alternative:

```text
goat admin operator-key list --status all (find the person's requested and active keys)
goat admin operator-key revoke <id> (once for each one, or use the console's Operator keys page)
do not offboard the request again; it is already offboarded, and the console answers 409
```

## Read more

- [`docs/design/three-stage-candidate-onboarding.md`](../../../docs/design/three-stage-candidate-onboarding.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
