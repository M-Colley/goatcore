# X-CONSOLE-003: the request was completed, but the sponsor approval was not recorded

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-CONSOLE-003` is an error of `goat-id-console` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-CONSOLE-003` or `goatbuilder explain X-CONSOLE-003`.

## What it means

The identity console answered sponsor_approval_not_recorded: it saved the completed request and then could not record the sponsor approval, so the request still waits for a sponsor. The HTTP status is 409 when another site owns the request and 500 otherwise; for a 500 the cause is in the console's log only.

## Why it happens

- the console's database refused or lost the write
- someone else decided the request at the same moment
- another site owns the request, so only that site records its approval

## What to do

One line per step or alternative:

```text
open the request in the onboarding queue and check its current state, then approve it again if it still waits for a sponsor
```

## Read more

- [`docs/design/three-stage-candidate-onboarding.md`](../../../docs/design/three-stage-candidate-onboarding.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
