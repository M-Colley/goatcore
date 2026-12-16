# X-DECOYTUNE-005: the tuning campaign stopped because an earlier run's range is not removed

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-005` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-005` or `goatbuilder explain X-DECOYTUNE-005`.

## What it means

Each run records whether its range was removed (ADR 1342 Amendment 1). A run whose removal is outstanding names its range, and the campaign starts no further run until that range is gone, so no range outlives its run unnoticed. The message names the range.

## Why it happens

- goatbuilder could not remove the range at the end of a run: a virtual machine, network or volume of the range still exists

## What to do

One line per step or alternative:

```text
remove the named range with goatbuilder, check that none of its machines, networks or volumes remain, then mark the run's removal as removed and restart the campaign
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
