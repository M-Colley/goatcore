# Round-trip validation — the last federation check, and the only one a publisher can make alone

Every other federation assertion we have requires shell on **both** sides. `ops/federation-drill/`
reads the partner's store directly; the smoke harness inspects both routers. A real publisher has
neither, so until now the sending side had no way to learn whether anything it published ever
arrived.

**A round trip closes that gap.** The publisher stages a nonce under one of its release sets, its
republisher lifts it onto its wire name, and it waits for the counterparty's acknowledgement to come
back under theirs. A pass means four things at once:

1. the sample crossed the peering,
2. the **partner's own router** delivered it to a process on their side,
3. the payload arrived unmangled — the ack carries a digest of what they received,
4. the answer returned across the same agreement.

It is the last stage because it is the only one that fails when any earlier stage silently
half-works. A link can be ESTABLISHED, authenticated, and carrying zero data with no denial logged
; one-way checks pass in several of those states and a round trip does not.

## It needs no additional access

The check rides entirely on the two grants the agreement already makes:

| Leg | Key | Grant it uses |
|---|---|---|
| probe out | staged `release/<set>/fedcheck/<nonce>`, crosses as `from/<us>/<set>/fedcheck/<nonce>` | our republisher, then our egress — our own wire name |
| ack back | staged `release/<their set>/fedcheck-ack/<nonce>`, arrives as `from/<them>/<their set>/fedcheck-ack/<nonce>` | their republisher, then our ingress — their landing prefix |

No new ACL rule, no new subject, no widening. If the check cannot pass, the agreement's own lanes
are not working — which is exactly what it exists to report.

## It needs a store on each side

Both halves find what crossed by a REST `GET`: `responder.py` reads
`from/<them>/**/fedcheck/*`, and `fedcheck.sh` reads `from/<them>/**/fedcheck-ack/<nonce>`. A
REST `GET` is a zenoh query, and a query is answered only from a storage (or a queryable). It
never sees a sample that was delivered live and not stored. So each core needs a store covering
`from/<them>/**`, the landing prefix of the partner it peers with:

| Side | Reads | Needs a store on |
|---|---|---|
| receiving, `responder.py` | the probes | `from/<publisher>/**` on the receiving core |
| publishing, `fedcheck.sh` | the acks | `from/<responder>/**` on the publishing core |

A peering declared in `zenoh_sovereign_peerings` gets that store: the goat-zenoh role renders
`sovereign_from_<partner>` on `from/<partner>/**` (ADR 1234). A peering wired by hand, or one whose
core was rendered without that entry, has no store. Then the probes arrive and live
subscribers (a dashboard, `goat sub 'from/<them>/**'`) see them, but every `GET` answers `[]`:
the responder never acknowledges, and `fedcheck.sh` times out. The fault is in the store, not in
the peering.

To tell the two apart on the receiving core, while the publisher sends:

```bash
curl -s 'http://127.0.0.1:8000/from/<them>/**/fedcheck/*'   # [] while a live subscriber sees probes: no store
```

Phase 14 reports this state before it reaches the round trip: its `persistence/<dir>/<set>` check
(`docs/design/federation-acceptance.md`) fails when no store of the receiving core subscribes to
the key.

## Running it

On the receiving sovereign, once, with its store on `from/<them>/**` in place (above):

```bash
python3 responder.py from/<them> release/<one of our sets>   # e.g. from/zagros release/weather
```

On the publishing sovereign, whenever you want the answer:

```bash
./fedcheck.sh release/<one of our sets> from/<them> [timeout] [gap]   # e.g. release/weather from/xaa 20 1
```

Until an acknowledgement arrives, `fedcheck.sh` stages a probe with a fresh nonce: the first
resend `gap` seconds after the first probe (default 1, and never sooner than its half-second
poll), each later one twice as long after the one before, up to 4 seconds (or the gap, when
longer). An acknowledgement of any probe it sent completes the round trip. A 25-second wait at
a half-second gap sends 9 probes, so a run leaves at most that many probe keys and
acknowledgements per set in the stores. Each read waits no longer than the time left, so the
check ends within its timeout and one second. The partner's edge
downsamples what it receives from us: a second sample inside its interval is dropped with
nothing logged. When both sides run phase 14 at once, our probe can arrive just behind their
responder's acknowledgement of their own probe and be dropped; the next probe, one gap later,
gets through. The nonce is fresh each time because the responder answers a key once only. A
first probe our core refuses (anything but HTTP 2xx) fails the check at once, naming the
status; once a probe is staged, a later refusal (a core under load) is counted and the check
keeps waiting. A core that never answers is named as such. Phase 14 passes its own sample gap, which is never
shorter than the agreement's rate allows.

`responder.py` reads `BASE` (default `http://127.0.0.1:8000`) as `fedcheck.sh` does. An
acknowledgement it cannot write is logged on stderr and tried again on later passes, up to
25 times; it does not stop the responder.

Phase 14 (`ops/federation/standup/acceptance.sh`) runs it once per set we offer, and, when the
partner's surface is reachable (a drill), once per set they offer in the other direction. It
streams `fedcheck.sh` to the host that runs it (`bash -s` over ssh); nothing is copied there.

Phase 14 also starts our responder for the partner, before its checks, by streaming
`responder-start.sh` followed by `responder.py` over the same ssh:

```bash
{ cat responder-start.sh responder.py; } | BASE=<our REST> bash -s -- from/<them> release/<one of our sets>
```

The responder runs detached as `goat-fed-responder.py:from/<them>:<sha256 of responder.py, 12 hex>`
and outlives the run, so the partner's phase 14 finds it whenever it runs. A second start keeps
the running one; a changed `responder.py` replaces it. Its output is discarded.
`FED_ACCEPTANCE_RESPONDER=0` leaves the responder to the operator.

## Measured

On a live two-region peering:

| State | Result |
|---|---|
| healthy | **PASS**, 538–539 ms |
| partner's responder stopped | **FAIL** in 8 s |
| peering edge stopped | **FAIL** in 8 s |
| edge restarted | **PASS** again, 538 ms |

The two failures matter as much as the pass: a check that cannot fail is not a check. Both
are states in which a one-way assertion still reports success.

## What it does not prove

- **Not a liveness monitor for the release set.** It proves the lanes carry; it says nothing about
  whether the data you meant to publish is being published.
- **Not an integrity guarantee end to end.** The digest covers the payload as the responder received
  it. A party that wanted to lie about receipt could.
- **Not a substitute for the refusal checks.** It proves what crosses, never what must not; keep
  asserting that an ungranted prefix stays out.
