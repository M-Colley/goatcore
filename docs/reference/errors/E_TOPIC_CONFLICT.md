# E_TOPIC_CONFLICT: the topic already exists

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `E_TOPIC_CONFLICT` is printed by `goat`. The same text offline: `goat explain E_TOPIC_CONFLICT` or `goatbuilder explain E_TOPIC_CONFLICT`.

## What it means

`goat topic create` was asked for a key reserved by an active or retired topic.

## Why it happens

- another registration already uses the key
- a retired registration still reserves the key

## What to do

One line per step or alternative:

```text
For an active topic, run goat topic show <topic> to review its registration.
For a retired topic, choose a different key or version the topic (docs/design/pubsub-best-practices.md).
```

## Read more

- [`docs/design/goat-cli-error-codes.md`](../../../docs/design/goat-cli-error-codes.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat` exits with 1.
