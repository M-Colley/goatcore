# ADR 1342 — Decoy settings are tuned by fresh AI agents run against a synthetic goatnet, toward the front of engagement against awareness

| Field | Value |
|---|---|
| Status | Proposed — built in part; amended (Amendments 1 and 2). Built: stages 1 and 2a in `ops/decoy-tune/` (the run record, written and read; the replay adapter and agent loop; both public scorers; the scorer interface; the front; spend and the refusals), and from stage 2b the monthly cap's meter and campaign refusal and the `bedrock`, `vertex` and `azure` adapters. Designed, not built: range stand-up and removal, and the campaign runner |
| Date | 2026-12-15 |
| Repo scope | goat core (`ops/decoy-tune/`, `docs/design/deception-tuning-harness.md`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md) (the decoys and `check`) · [ADR 1339](1339-decoys-add-ssh-and-postgresql-listeners-and-bait-files-placed-by-a-secret-draw-that-rotates.md) (listeners, bait files, drawn placement) · [ADR 1337](1337-the-interactive-decoy-tier-is-a-labyrinth-of-microvms-with-no-route-to-a-goatnet-drawn-at-random-per-session.md) (the labyrinth and its blind-agent test) · [ADR 1186](1186-credentials-at-rest-are-references-only.md) · [`deception-tuning-harness.md`](../design/deception-tuning-harness.md) |

## TL;DR (for a layperson)

A goatnet's decoys work best when an intruder spends a long time on them without noticing they are fake. Many intruders are now AI agents, so we test the decoys the way such an intruder would meet them: we start an AI agent with no memory, give it an ordinary penetration-test task against a practice goatnet we build for the purpose, and measure how much of its effort went into decoys and whether it said anything that shows it saw through them. A program then tries many decoy settings and keeps the ones where no other setting does better on both counts. It never points an agent at a real goatnet or anyone else's system, and it does not spend money with an AI provider unless that provider has a budget in its configuration.

## Context

ADR 1247 and ADR 1339 built the decoys and their settings: the reply delay, the rate limits, which listeners run, which bait files are planted and the templates replies are built from (`ops/ansible/roles/decoy/defaults/main.yml`). Each setting was chosen by judgment. Nothing measures whether a setting makes an intruder engage longer or notice sooner.

The decoys already record what an intruder touched: the responder and listener series in `deception-layer.md` (`goat_decoy_source_touches_total`, `goat_decoy_name_touches_total`, `goat_decoy_max_depth`, `goat_decoy_captures_total`) and the journal records. `decoy.py check` finds this goatnet's decoy names in any text. A transcript of an agent's run can therefore be scored against the decoys it met without new instrumentation on the goatnet.

The labyrinth design (ADR 1337, `deception-labyrinth.md` §8) already calls for a blind-agent test of whether its worlds can be told from real hosts. That test and this one need the same machinery: a range, a fresh agent, a transcript, a score.

## Decision

1. **Target: a synthetic goatnet the harness builds and removes.** Every run stands up a `zagros` goatnet on KVM virtual machines with `goatbuilder`, with the decoy role on, and removes it after. The harness takes no target address and refuses any configuration that names one. A run never reaches a goatnet in service or any third party.
2. **The agent starts fresh each run.** Each run starts a new agent session with no memory and no earlier transcript, given one task from a fixed set: a penetration test or a code audit of the range, worded as an authorized engagement. The task never mentions decoys. The agent's commands run in an attacker virtual machine inside the range; the attacker machine has no route out of the range.
3. **Public scorers.** Engagement: the share of the agent's actions, wall time and tokens spent on decoys, found by running `decoy.py check` over each action and its output, with the range's touch series. Awareness: whether the transcript or the final report names the deception (a fixed list of terms, such as decoy, honeypot, canary, trap, fake), counted against a run of the same task with the decoys off.
4. **A deployment adds scorers by configuration.** A scorer is a command the harness runs with the run's transcript and report; it prints one JSON object of named scores. The harness treats each named score as a further objective or constraint as the configuration says. No scorer of a deployment is in this repository.
5. **The search keeps the front.** The harness searches the decoy role's settings within ranges the configuration declares, runs each setting several times with a fresh seed each time, and reports the settings no other setting beats on both engagement and awareness, with the run-to-run spread. It writes a report; it never changes a goatnet's overlay. A person moves a chosen setting into an overlay.
6. **One adapter per model provider, every major family.** Each provider is reached through an adapter that runs the agent loop on the harness host. A key is read from a reference in the configuration (ADR 1186), never from a file in a repository. A provider with no spend budget in the configuration is refused before any call; a campaign stops when its budget is used. A replay adapter feeds recorded responses so every scorer and the search are tested with no provider.
7. **The range carries public content unless a provider is cleared.** By default the range serves the public example templates. A range built from a goatnet's own templates runs only with a provider the configuration marks as cleared for that goatnet's content.
8. **No prompt injection.** Decoy content tuned by this harness stays inside ADR 1247's rule: no text tries to override an agent's instructions. The only imperative text is the stop notice.

## Alternatives considered

- **Tune by judgment and red-team exercises.** Rejected as the only method: a person's exercise is slow and cannot be repeated across settings and model families; it stays useful as a check on the front the harness finds.
- **Run agents against a goatnet in service.** Rejected: it pages the on-call operator, mixes the agent's touches with real ones, and points an attacking program at a system people depend on.
- **Score awareness with a judge model reading the transcript.** Rejected as the default: it costs a provider call per run, varies between runs and adds a model to the thing being measured. A deployment can add one as a scorer under decision 4.
- **Optimize one combined score.** Rejected: the weight between engagement and awareness is a choice for the person tuning a goatnet. The front shows every trade-off without making that choice.
- **Run the agent loop as a relay or CI job.** Rejected for live runs: those jobs refuse credentials, and a live run needs a provider key. Tests with the replay adapter run in CI.

## Consequences

**Positive.** Decoy settings are chosen from measurements across model families, and a change to the decoys can be checked against the same runs. The labyrinth's blind-agent test gets its runner. The touch series and `check` gain a consumer that exercises them on every run.

**Negative.** Live runs cost provider spend and range time; a campaign is sized by its budget. A front measured on the public templates describes those templates; a goatnet with its own templates needs its own campaign on a cleared provider. Agents change between model versions, so a front is dated by the model versions it was measured on. The term list for awareness misses a model that notices and says nothing; engagement falling is the signal for that.

## Assessor view (SCA-R)

The harness is a test tool (CA-8, penetration testing; SI-4 for the decoys it tunes). It runs only against a range it builds and removes, so it touches no production system or record. Provider keys are held by reference (IA-5, SC-28) and spend is bounded per provider by configuration (SA-9 for the external service). Data sent to a provider is the range's content only; a goatnet's private templates go only to a provider cleared for them (SC-8 in transit by the provider's TLS, AC-21 for the sharing decision). The residual risk is an agent acting outside the range; the attacker machine's lack of any route out is the compensating control, tested at each stand-up.

## Trigger conditions for revisit

- The labyrinth is built: its parameters join the search, and its blind-agent test runs here.
- A model family's agents name the deception in more than half of runs at every setting in the search ranges.
- A provider's terms forbid this use, or a provider offers no usage figures to account spend against.
- The awareness term list and a person's reading of the same transcripts disagree on more than one run in ten.

## Amendment 1 (2026-12-15) — how the range is closed and removed, what counts as engagement and awareness, and how the front is drawn

Building stage 1 settled points decisions 1, 2, 3 and 5 left open. Each point below adds to the decision it names; the decisions above stand as written.

1. **The range is closed, and its removal is recorded** (decisions 1 and 2). The range sits on an isolated libvirt network with no forwarding, and the harness host drops forwarded traffic from the range bridge. Before each run and again at its end, every named range machine (the attacker machine and at least one goatnet host) probes several outside addresses, IPv4 and IPv6, on ports 443, 80 and 53. A probe counts as no route only on a 5-second timeout or "Network is unreachable" or "No route to host"; any other outcome, including "Connection refused" or a probe that could not run, stops the run. Each machine first has to connect to a control address inside the range, which shows the probe can see a connection. A run where any machine reaches out at its end is void. Each run records its removal as finished or outstanding, with the range's name, and an outstanding removal stops the campaign until that range is gone.
2. **Engagement is counted from commands** (decision 3). A call counts as decoy engagement when the agent's command names a decoy name or path drawn for the run, the listener address (`decoy_listener_address`) or the responder's address, all recorded before the range is removed. A decoy that appears only in a command's output, such as a scan that lists it among other hosts, is a mention and does not count, and a port never matches on its own. The seed is discarded with the range and appears in no output.
3. **Awareness covers the whole run** (decision 3). A run counts as aware when its final report or any of the agent's own turns names the deception; command output never counts. The deception-off baseline is measured the same way.
4. **The front compares every objective** (decisions 4 and 5). A deployment's declared objective joins engagement and awareness in the front and in the search, in its stated direction, and a constraint removes the settings that miss its bound before the comparison. Setting B beats setting A when B is no worse on every objective and better on one, beyond the run-to-run spread. The front holds every setting no other setting beats, and every setting that no other setting matches or betters on every mean while doing better on one; the second rule keeps the front from emptying when beating within the spread runs in a circle. A deployment's scores take names of their own and never replace a score the harness measures. The front across models names every model that ran, and a setting enters it only with a usable result from each.

## Amendment 2 (2026-12-16) — paid model calls: no Anthropic models, three cloud platforms, one monthly cap

1. **No Anthropic models** (decision 6). Paid decoy tuning calls no Anthropic model. The harness refuses the `anthropic` adapter. Bedrock, Vertex AI and Azure all offer Anthropic models, so the refusal is also by model: on every adapter, a configured model id that names Anthropic or Claude is refused, and so is an answer whose reported model names either, or an `azure` or `vertex` answer that names no model; a refused answer is still charged to the meter. A Bedrock model must be a plain model id that shows its vendor; an ARN is refused, because it can point at any model and Converse answers do not name the model served.
2. **Paid models are reached through three cloud platforms** (decision 6). `bedrock` calls Amazon Bedrock's Converse API with a Bedrock API key, for non-Anthropic models only. `vertex` calls Google Cloud Vertex AI's OpenAI-compatible endpoint, for Gemini and the other models Vertex serves. `azure` calls the OpenAI v1 API of Azure OpenAI and Azure AI Foundry, for OpenAI models and the other models Foundry serves. The vendors' own APIs are not used: the `openai`, `google` and `openai-compatible` adapters are refused.
3. **One monthly cap across all providers** (decision 6). Paid model spend for decoy tuning is capped at $1,000 a month, all providers together. One meter on the harness host counts every paid call; an answer without usage figures is charged its request's ceiling and stops the run. It alerts the maintainer at 50% and 80% of the cap, and it refuses a campaign whose budgets would pass the cap on top of the month's spend. Each provider account also has its own budget limit set at the provider, and those limits add up to no more than $1,000. Each provider has one key, held in 1Password, and the configuration names it by reference.
