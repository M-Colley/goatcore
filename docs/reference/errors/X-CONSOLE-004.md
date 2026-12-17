# X-CONSOLE-004: the console could not confirm whether the approval was recorded

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-CONSOLE-004` is an error of `goat-id-console` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-CONSOLE-004` or `goatbuilder explain X-CONSOLE-004`.

## What it means

The identity console answered HTTP 500 approval_unconfirmed to a sponsor or admin approval: it sent the approval to its database and got no answer, so the approval may or may not be recorded. The message also names what was saved before it. The cause is in the console's log only.

## Why it happens

- the connection to the console's database was lost while the approval was written
- the console's database restarted or ended the session at that moment
- the request was cancelled before the database answered

## What to do

One line per step or alternative:

```text
open the request in the onboarding queue and check its current state
approve it again only if it still waits for this approval
```

## Read more

- [`docs/design/three-stage-candidate-onboarding.md`](../../../docs/design/three-stage-candidate-onboarding.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
