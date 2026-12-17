# X-CONSOLE-002: the request was updated, but the approval was not recorded

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-CONSOLE-002` is an error of `goat-id-console` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-CONSOLE-002` or `goatbuilder explain X-CONSOLE-002`.

## What it means

The identity console refused an admin approval with approval_not_recorded after it had saved the completed request, the person's relationship, or both; the message names which. The approval itself was not recorded, so the person was given no access. The HTTP status is 400, 403, 409, 500 or 503, and for a 500 or 503 the cause is in the console's log only.

## Why it happens

- the organization is not registered, or the request is not attached to it
- the request no longer passes the onboard check
- another site owns the request, so only that site records its approval
- the console's database refused or lost the write
- the org registry could not be read, so the console could not check the organization (503)

## What to do

One line per step or alternative:

```text
correct what the message names, then approve the request again; what was saved stays saved
for a 500 or 503, open the request in the onboarding queue and check its current state before approving it again
```

## Read more

- [`docs/design/three-stage-candidate-onboarding.md`](../../../docs/design/three-stage-candidate-onboarding.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
