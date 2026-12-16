# X-DECOYTUNE-006: the tuning campaign stopped at the monthly cap on paid model spend

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-006` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-006` or `goatbuilder explain X-DECOYTUNE-006`.

## What it means

Paid model spend for decoy tuning has a monthly cap. The harness keeps month-to-date spend in a meter file on the harness host, alerts at 50% and 80% of the cap, and refuses a campaign whose paid budgets would pass the cap on top of this month's spend. The message says which of these stopped the campaign.

## Why it happens

- month-to-date spend plus the campaign's budget_usd would pass cap.monthly_usd
- the alert command failed, so an alert at 50% or 80% of the cap was not sent
- another campaign holds the meter; one campaign runs at a time
- a line of the meter file cannot be read, so month-to-date spend is unknown
- a paid provider was called without a held meter

## What to do

One line per step or alternative:

```text
lower the campaign's budget_usd to fit what is left this month, or wait for the next month (UTC)
fix the alert command named in cap.alert and restart the campaign; the alert is sent before the next run
wait for the other campaign to end
restore the meter file from the provider's usage report; never delete it to clear the refusal
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
