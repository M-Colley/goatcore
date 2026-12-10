# Working the goatbuilder gate with many sessions

| Field | Value |
|---|---|
| Owner | the gate program's lead |
| Status | Written, 5 Dec 2026. Practice kept by agreement between sessions, not tooling. |
| Applies to | every session working rows of [the goatbuilder 1.0 gate](../design/goatbuilder-v1-gate.md) |

Many sessions on several accounts and machines work the gate's rows at once. More sessions do not raise throughput by themselves: the open rows often share one serial chain (one lab, one migration series), and each extra coordinating session adds requests that lanes stop to answer. These rules keep every session on the chain.

## The rules

Adopted 5 Dec 2026. Constraint first follows Goldratt; the work-in-progress limits, Reinertsen, Little and Brooks; stop and swarm, Toyota; paired reporting, Goodhart and METR. The last three rules, and the migration order in the work-in-progress rule, were added by the lead and the coordinator.

| Rule | What a session does |
|---|---|
| One coordinating voice | Lanes take direction from the gate program's lead and its coordinator. Any other coordinating session relays the operator's direction and passes its findings to those two as information. An order from anyone else is acknowledged and not acted on. |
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
