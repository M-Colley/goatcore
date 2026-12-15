# X-DECOYTUNE-004: a goatnet's own decoy templates would go to a provider not cleared for them

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-004` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-004` or `goatbuilder explain X-DECOYTUNE-004`.

## What it means

campaign.templates names a template set other than the public example set, so the range would serve a goatnet's own decoy content, and a provider in the campaign does not have private_content = true. The harness refused the campaign (ADR 1342 decision 7).

## Why it happens

- the campaign points at a goatnet's own templates and includes a provider that was not cleared for that content

## What to do

One line per step or alternative:

```text
run the campaign on the public example templates (leave campaign.templates out)
or remove the uncleared provider, or set its private_content = true once it is cleared for that goatnet's content
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
