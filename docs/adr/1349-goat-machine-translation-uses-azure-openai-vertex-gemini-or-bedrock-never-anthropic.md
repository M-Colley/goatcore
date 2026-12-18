# ADR 1349 — goat's machine translation uses Azure OpenAI, Vertex AI Gemini or a non-Anthropic Bedrock model, never an Anthropic model API

| Field | Value |
|---|---|
| Status | Proposed. Built in the change that adds it: `ops/scripts/model_provider.py`, used by `ops/scripts/translate-ftl.py` and `ops/scripts/translate-po.py`; the `docs-translation-gate.yml` fill reads the `GOAT_TRANSLATE_AZURE_OPENAI_KEY` secret. No provider key is configured, so the fill skips with a notice |
| Date | 2026-12-16 |
| Repo scope | goat core (`ops/scripts/`, `.github/workflows/docs-translation-gate.yml`) |
| Amends | [ADR 1024](1024-goat-cli-internationalization.md) (the model API that fills missing translations) |
| Supersedes | — |
| Superseded by | — |
| Related | [`../design/goat-cli-i18n.md`](../design/goat-cli-i18n.md), [`../design/goat-cli-hosted-docs.md`](../design/goat-cli-hosted-docs.md) |

## TL;DR (for a layperson)

goat ships its command-line tools and documentation in many languages. A script fills in a language's missing messages by sending the English to a machine-translation model, and a person can run it, or a release engineer can start it in CI. That script now talks to one of three cloud services: Microsoft's Azure OpenAI (the default), Google's Vertex AI with a Gemini model, or Amazon Bedrock with a model that is not Anthropic's. The project does not use Anthropic model APIs in goat, so the script refuses to send anything to one. Nothing changes in what an operator runs: the translations are still built into the tools, and nothing translates at run time.

## Context

ADR 1024 builds the translated catalogs into the binary and keeps the English as the master copy. Its 2026-11-02 addendum made `ops/scripts/translate-ftl.py --apply` the optional way to fill the gaps. That tool, and its sibling `ops/scripts/translate-po.py` for the documentation book, called the Anthropic Messages API directly, read `ANTHROPIC_API_KEY`, and defaulted to a Claude model. The CI fill in `.github/workflows/docs-translation-gate.yml` read an `ANTHROPIC_API_KEY` repository secret, which was never set, so the fill always skipped.

The project does not use Anthropic model APIs in goat: no automated model call built into goat, a goatnet or their pipelines goes to Anthropic. The accepted routes are AWS Bedrock with a non-Anthropic model, Google Vertex AI, and Azure AI.

## Decision

1. **One adapter.** Both translation tools send their requests through `ops/scripts/model_provider.py`, standard library only. It accepts three providers, chosen with `--provider` or `GOAT_TRANSLATE_PROVIDER`:
   - `azure-openai`, the default: Azure OpenAI chat completions. `GOAT_TRANSLATE_AZURE_OPENAI_KEY` (secret), `GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT`, `GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT` (or `--model`).
   - `vertex`: Vertex AI `generateContent` on a Gemini model from the `google` publisher. `GOAT_TRANSLATE_VERTEX_ACCESS_TOKEN` (secret), `GOAT_TRANSLATE_VERTEX_PROJECT`, `GOAT_TRANSLATE_VERTEX_LOCATION` (default `global`), `GOAT_TRANSLATE_VERTEX_MODEL` (or `--model`).
   - `bedrock`: the Bedrock Converse API with a Bedrock API key. `GOAT_TRANSLATE_BEDROCK_API_KEY` (secret), `GOAT_TRANSLATE_BEDROCK_REGION`, `GOAT_TRANSLATE_BEDROCK_MODEL` (or `--model`).

   No provider has a default model, because a model named in the tree would one day be retired; a missing one stops the run with the setting's name. Each provider has its own output limit per request, 16384 tokens for `azure-openai` and `vertex` and 5000 for `bedrock`, and `GOAT_TRANSLATE_MAX_OUTPUT` changes it for a model that allows less or more.
2. **Refusals, before any request.** The adapter refuses a model or deployment name containing `anthropic` or `claude`; any other provider name; a Bedrock ARN or inference-profile id, which does not name the model that runs; a Vertex model that is not a `gemini-` id; and an Azure endpoint other than an Azure OpenAI resource (`https://<name>.openai.azure.com` or `https://<name>.cognitiveservices.azure.com`, no path), which keeps out Azure AI Foundry endpoints that serve other vendors' models. The adapter follows no redirect, so the key goes only to the endpoint that was checked. It also refuses a reply whose reported model names Anthropic or Claude, and an Azure OpenAI or Vertex reply that reports no model, since an Azure deployment name does not show the model behind it. A Bedrock Converse reply never reports a model; there the request names the model itself. A refusal stops the run; it is never retried.
3. **Only a complete reply is used.** A reply cut off at the output limit, stopped by a content filter or ended for any other reason than the normal one fails that request with the reason, and nothing from it is written. A dropped connection or an unreadable reply is tried three times and then fails that request, not the run.
4. **CI.** The `docs-translation-gate.yml` fill reads the `GOAT_TRANSLATE_AZURE_OPENAI_KEY` secret and the `GOAT_TRANSLATE_AZURE_OPENAI_ENDPOINT` and `GOAT_TRANSLATE_AZURE_OPENAI_DEPLOYMENT` repository variables. Without the secret it skips with a notice, as before. No provider key is configured yet.
5. **Proof without a provider.** `model_provider.py --self-test` checks every refusal and each provider's request and reply against a stub, and the redirect rule against two local servers; `translate-ftl.py --self-test`, which the goat-cli and goatbuilder pull-request workflows run, includes it.

Everything else in ADR 1024 stands: catalogs are compiled in, English is the arbiter, contract tokens survive translation or the entry is refused.

## Alternatives considered

- **Keep the direct Anthropic call.** Rejected: the project does not use Anthropic model APIs in goat.
- **One provider only.** Simpler, but it ties every deployment and release engineer to one cloud account. The three providers share one small adapter, and the default is the one CI configures.
- **A third-party multi-provider client library.** It would add a dependency to two scripts that need one HTTPS POST each, and such libraries route to Anthropic too, so the refusals would still have to be written here.
- **Accept Bedrock inference profiles.** A profile id or ARN does not say which model serves the request, so the refusal of Anthropic models could not be checked before the call.

## Consequences

**Positive.** No goat tool or workflow can send a request to an Anthropic model API; the refusal is tested on every pull request that changes the goat CLI or goatbuilder. A release engineer can fill translations from whichever of the three clouds their organisation has.

**Negative.** Until a provider key is configured, `--apply` runs only where someone holds a key, and the CI fill skips. Translations from a different model may read differently from earlier ones; the contract-token check still refuses any entry that changes a token.

## Assessor view (SCA-R)

The control is a deny list and an endpoint allow list enforced in code before any network call (SA-9 external system services, SC-7 boundary protection for outbound calls). Secrets come only from the environment or a GitHub Actions secret, never from a file in the tree (IA-5). The translation tools are build-time only; a goatnet makes no model call at run time, so the air-gap posture of ADR 1024 is unchanged. Residual risk: a provider renaming a model so that neither word appears; the reply's reported model is checked as a second line on Azure OpenAI and Vertex, and Bedrock reports none.

## Trigger conditions for revisit

- CI is given a provider account other than Azure OpenAI.
- One of the three providers serves an Anthropic model under a name the refusal does not catch.
- A goat tool or service other than the translation tools needs a model API.
