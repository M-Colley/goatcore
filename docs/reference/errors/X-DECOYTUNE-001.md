# X-DECOYTUNE-001: the tuning campaign file is missing a field or holds a value the harness cannot use

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-001` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-001` or `goatbuilder explain X-DECOYTUNE-001`.

## What it means

decoy_tune.py read the campaign file (ADR 1342) and found a required field missing, or a field whose value is not one it accepts. The message names the field. Nothing ran.

## Why it happens

- a required field of [campaign] (range, tasks, limits) or of a provider (models, prices) is missing
- a task, adapter, tuned variable or listener or bait kind is not one the harness knows
- a deployment scorer's score is not declared as objective, constraint or report, or takes a name the harness measures or another scorer declares
- the file is not valid TOML, a table is given as a plain value, or a number is not finite (nan, inf)

## What to do

One line per step or alternative:

```text
add or correct the field the message names; docs/design/deception-tuning-harness.md section 6 shows each field
run decoy_tune.py check-config <file> until it prints config ok
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
