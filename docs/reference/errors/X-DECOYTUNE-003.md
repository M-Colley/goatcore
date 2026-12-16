# X-DECOYTUNE-003: a model provider was refused, or its answer stopped the run

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-DECOYTUNE-003` is an error of `decoy_tune.py` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-DECOYTUNE-003` or `goatbuilder explain X-DECOYTUNE-003`.

## What it means

A paid provider runs through the bedrock, vertex or azure adapter, with a key given by reference, a spend budget above 0 and the monthly cap in [cap] (ADR 1342 decision 6 and Amendment 2). No Anthropic model is used. The message names the provider and the reason. A refusal at configuration makes no call; an answer other than HTTP 200 stops the run.

## Why it happens

- providers.&lt;name>.adapter is anthropic, openai, google or openai-compatible, which are refused
- providers.&lt;name>.models names an Anthropic or Claude model, or the provider reported serving one
- providers.&lt;name>.budget_usd is absent or 0: no spend has been approved for this provider
- providers.&lt;name>.key holds the key itself instead of { env = "NAME" }, { file = "/path" } or { command = [...] }
- the campaign has spent all but less than one run's ceiling of the provider's budget
- the environment variable the key reference names is empty, or the key command failed
- [cap] is missing or incomplete, or the paid budgets together pass cap.monthly_usd
- the provider answered with an error, such as its own budget limit being reached

## What to do

One line per step or alternative:

```text
name a non-Anthropic model on the bedrock, vertex or azure adapter
get the spend approved, then set providers.<name>.budget_usd within the monthly cap
move the key into an environment variable, a file or a command that prints it, and reference it
lower campaign.limits.tokens, or raise the budget once approved
complete [cap]: monthly_usd, meter and alert
read the provider's answer in the message; a reached provider-side limit waits for the next month
```

## Read more

- [`docs/design/deception-tuning-harness.md`](../../../docs/design/deception-tuning-harness.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
