# E_DECOY_SEED_MISSING: goat decoy check has no decoy seed

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `E_DECOY_SEED_MISSING` is printed by `goat`. The same text offline: `goat explain E_DECOY_SEED_MISSING` or `goatbuilder explain E_DECOY_SEED_MISSING`.

## What it means

goat decoy check recognizes a decoy by recomputing its keyed tag from the goatnet's decoy seed (ADR 1247). GOAT_DECOY_SEED was unset, or shorter than 32 characters, so nothing could be recognized and nothing was checked.

## Why it happens

- the seed was not resolved from the goatnet's secret store into GOAT_DECOY_SEED for this command
- GOAT_DECOY_SEED holds something other than the seed (a reference, or a truncated value)

## What to do

One line per step or alternative:

```text
resolve the goatnet's decoy seed from its secret store into GOAT_DECOY_SEED for the one command, then run goat decoy check <text> again; the seed is never an argument and never written to a file
```

## Read more

- [`docs/design/deception-layer.md`](../../../docs/design/deception-layer.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat` exits with 2.
