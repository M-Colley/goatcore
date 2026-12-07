# NetBird load test, run 1: Rosenpass at 50 peers on the pinned version (2026-12-07)

**Question.** Step 2 of ADR 1303: at 50 peers, does NetBird 0.71.4 with
Rosenpass on reproduce the Signal saturation that ADR 0602 and ADR 1134
describe (Signal traffic dominated by Rosenpass's 524,160-byte public key,
peer uplinks full, connections not forming, offers repeating)? A run with
Rosenpass off on the same hosts is the baseline.

**Method.** `ops/netbird-loadtest/` as committed with this record, on two cloud hosts. The run used these scripts; only `report.py` changed after it, to take uplink rates over each peer's own sample span.
- **Stack host:** goat's management (patched netbird-mgmt), signal-server, NetBird relay
  0.82.0 and postgres-spock at the pins of record. Signal and management run under the
  fleet limits of 1 CPU / 512 MiB.
- **Peer host:** 50 NetBird 0.71.4 clients, each in its own network namespace with its
  uplink shaped to 2 Mbit/s (`tc tbf`).
- **Runs:** `baseline` (Rosenpass off), then `rosenpass` (`--enable-rosenpass`). Each
  run lasted about 30 minutes:
  - warm: 50 peers brought up one after another (about 580 s);
  - churn: 900 s, one event every 10 s with seed 1 (31 down-up, 34 roams to a new
    address, 20 or 21 daemon restarts);
  - quiet: 300 s.
- **Samples:** the stack every 5 s. Every peer's `netbird status --json` and uplink
  counters every 30 s plus the time a sweep takes. Ten random overlay pings per sweep.
- **Message counts:** offers and answers come from the clients' own log lines, since the
  signal-server counts delivered messages but not attempts.

Data for each run is in `data/run1-<run>/`. The overlay address column is dropped
from `peers.tsv`. Rebuild the table with:

    ops/netbird-loadtest/report.py \
      baseline=docs/measurements/netbird-load-test-2026-12/data/run1-baseline,docs/measurements/netbird-load-test-2026-12/data/run1-baseline \
      rosenpass=docs/measurements/netbird-load-test-2026-12/data/run1-rosenpass,docs/measurements/netbird-load-test-2026-12/data/run1-rosenpass

**Results.**

| Metric | baseline (off) | rosenpass (on) |
|---|---|---|
| warm: peers reaching the full mesh | 50 of 50 (median 138 s) | 0 of 50 |
| warm / churn / quiet: peer pairs connected, % | 100.0 / 97.7 / 100.0 | 0.6 / 0.1 / 0.0 |
| warm / churn: overlay ping loss, % | 0.0 / 2.4 | 100.0 / 100.0 |
| warm / churn / quiet: Signal in, Mbit/s | 0.1 / 0.2 / 0.0 | 72.5 / 94.4 / 96.3 |
| Signal in, peak Mbit/s | 0.7 | 113.7 |
| warm / churn: uplink sent per peer, Mbit/s (cap 2) | 0.1 / 0.1 | 1.9 / 2.0 |
| warm / churn / quiet: offers and answers sent per s | 7.3 / 38.3 / 1.0 | 39.1 / 57.1 / 54.2 |
| Signal bytes in per offer or answer sent | 0.7–1.9 KB | 206–230 KB |
| Offers / answers sent, whole run | 27,618 / 11,724 | 91,346 / 24 |
| Client log lines `failed to send` / `context deadline exceeded` | 0 / 28 | 90,846 / 83,757 |
| Messages the signal-server delivered, whole run | 39,590 | 1,199 |
| Signal CPU, peak % of its 1 CPU / memory peak, MiB of 512 | 6 / 12.4 | 13 / 201.4 |
| Management CPU peak % / memory peak, MiB | 4 / 40.0 | 5 / 39.7 |
| Connected pairs quantum-resistant, % | 0 | 100 |

The full per-phase table is printed by `report.py`.

**What it shows.**
- **The saturation reproduces at 50 peers.** With Rosenpass on:
  - every peer's uplink runs at its 2 Mbit/s cap;
  - Signal takes in about 95 Mbit/s, the 50 uplinks combined;
  - 0 of 50 peers reach the full mesh, and overlay pings fail throughout;
  - offers repeat at about 55 a second through the quiet phase, with no churn left to
    cause them.
- **Almost no message completes.** Nearly every offer fails client-side with
  `DeadlineExceeded` before the upload of its 524,160-byte key finishes. The client
  then sends it again, so most of the Signal bytes belong to messages that never
  arrive. That is why bytes per offer sent (about 210 KB) are below one full key. The
  signal-server delivered 1,199 messages in the whole run, against 39,590 with
  Rosenpass off. Answers almost never go out (24), because few offers ever arrive.
- **The bottleneck is the peer uplink, not the signal-server.** Signal stays at 13 % of
  its CPU and 201 of 512 MiB, with no saturation rejections or rate limiting
  (`signal-metrics-final.txt`). Management is idle in both runs.
- **The few pairs that connect are quantum-resistant:** 5 peers had a handshake in warm.
- **The shaper dropped no packets.** The traffic is TCP to Signal, which slows to the
  uplink rate instead of overflowing the queue.

**Sampling.** With Rosenpass on, a status call takes about 4 s on a loaded daemon, so
a sweep of 50 peers took about 220 s instead of 30 s. That gave 2 sweeps in warm, 4
in churn and 1 in quiet. The connectivity percentages use every sweep: 5 of about
340 status calls failed and count as unconnected. Uplink rate needs two sweeps of a
peer in the phase, so quiet has none.
