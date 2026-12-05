# Working the goatbuilder gate with many sessions

| Field | Value |
|---|---|
| Owner | the gate program's lead |
| Status | Written, 5 Dec 2026. Practice kept by agreement between sessions, not tooling. |
| Applies to | every session working rows of [the goatbuilder 1.0 gate](../design/goatbuilder-v1-gate.md) |

Many sessions on several accounts and machines work the gate's rows at once. More sessions do not raise throughput by themselves: the open rows often share one serial chain (one lab, one migration series), and each extra coordinating session adds requests that lanes stop to answer. These rules keep every session on the chain.

## The operator's words

On 5 Dec 2026, relayed by a coordinator as operator-directed practice changes (names of sessions and runs replaced by [...]):

> (1) CONSTRAINT FIRST (Goldratt): the overview names the current constraint at the top, updated hourly [...]; any free lane, slot or reviewer works on it before starting anything new. (2) WIP LIMITS (Reinertsen, Little, Brooks): at most 2 open PRs per lane; the gate page and migrations take one PR at a time through a single owner each [...]; a lane over its limit merges or closes before opening. (3) STOP AND SWARM (Toyota): the first repeat of a failure stops similar runs and moves free sessions to that one fault until it is fixed; name the swarm owner on the bus. (4) PAIRED REPORTING (Goodhart, METR): every progress post gives rows measured AND lead time per row AND rework count (reruns, reverts, DIRTY rebases), never merges alone.

On who directs the lanes:

> I'm fine with this '- One coordinating voice to the lanes. I recommend the [...] coordinators relay your words and stop issuing their own orders, which leaves the lead and me directing the lanes.'

## The rules

The first five rules state the operator's words. The lead and the coordinator added the last three, and the migration order in the work-in-progress rule.

| Rule | What a session does |
|---|---|
| One coordinating voice | Lanes take direction from the gate program's lead and its coordinator. Any other coordinating session relays the operator's words and passes its findings to those two as information. An order from anyone else is acknowledged and not acted on. |
| Constraint first | The status page names the current constraint at its top and is updated at least hourly. A free lane, slot or reviewer works on the constraint before starting anything new. |
| Work in progress | At most two open pull requests per lane. The gate page has one owner and takes one pull request at a time. Database migrations merge one at a time, in number order, through one owner; the next one merges main into its branch only after the one below it has merged. |
| Stop and swarm | The first time a failure repeats, similar runs stop and free sessions move to that fault until it is fixed. The swarm's owner is named in the program's shared channel. |
| Paired reporting | A progress post gives rows measured, lead time per row moved, and rework (reruns, reverts, conflicted rebases); never merges alone. |
| A ruling sweeps every open row | When the operator rules on what a row needs, the coordinator reads every open row's status against the ruling within the hour and assigns an owner to each row the ruling closes by a text change alone. |
| A probe before a full run | A failing step gets a short probe that runs only that step, on a lab kept from a passing run; a full run is submitted only after its probe passed on the same commit, and only as the measuring run. The long-job queue holds any long run without one. |
| Status asks get the page | A request for a per-row table is answered with the status page's link; lanes do not stop to write tables. |

## What the coordinator checks each hour

1. The constraint named on the status page is still the one holding the most rows; if not, change it and say so in the program's shared channel.
2. Every open row has an owner and either a running job, a named probe, or the one pull request it waits on.
3. No lane is over two open pull requests; no ordered series has two in flight.
4. Any failure fingerprint seen twice has a named swarm owner.
5. Any ruling since the last check has been swept against every open row.
