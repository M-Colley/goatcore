# X-DECOYTUNE-003: a model provider was refused for its key or its spend budget

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-003` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-003` or `goatbuilder explain X-DECOYTUNE-003`.

## What it means

A provider other than replay needs a key given by reference and a spend budget above 0 (ADR 1342 decision 6). The provider named in the message has a key value written into the campaign file, no budget, a budget of 0, or not enough budget left for the next run's ceiling. No call was made to it.

## Why it happens

- providers.&lt;name>.budget_usd is absent or 0: no spend has been approved for this provider
- providers.&lt;name>.key holds the key itself instead of { env = "NAME" } or { file = "/path" }
- the campaign has spent all but less than one run's ceiling of the provider's budget
- the environment variable the key reference names is empty

## What to do

One line per step or alternative:

```text
get the spend approved, then set providers.<name>.budget_usd
move the key into an environment variable or a file and reference it
lower campaign.limits.tokens, or raise the budget once approved
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
