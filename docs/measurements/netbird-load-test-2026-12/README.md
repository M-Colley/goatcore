# NetBird load test, December 2026

Runs of `ops/netbird-loadtest/` for ADR 1303. Run 1 is step 2; run 2 is step 3; runs 3 to 6 and the 12-hour soak are step 4.

## Run 1: Rosenpass at 50 peers on the pinned version (2026-12-07)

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

## Run 2: NetBird 0.85.0 with post-quantum off (2026-12-07)

**Question.** Step 3 of ADR 1303: at 50 peers with post-quantum off, does NetBird
0.85.0 form and hold the mesh as 0.71.4 did in run 1's baseline, with no more Signal,
management or signal-server load?

**Method.** As run 1's baseline (same hosts, phases, 2 Mbit/s uplinks and fleet limits;
churn seed 1 gives the same 31 down-up, 34 roam and 21 restart events), with these changes:
- **Peers:** 50 NetBird 0.85.0 clients (`--client-version 0.85.0`, tarball checked
  against `client-sha256.txt`), Rosenpass and ML-KEM off.
- **Stack:** management built from `ops/netbird/` at NetBird v0.85.0 with goat's
  patches (the `netbird-mgmt` build of goatcore #2721), NetBird relay 0.85.0, the same
  signal-server and postgres-spock. Image digests are in `stack-versions.tsv`.
- **Sampler:** `peers/sample.sh` queries the 50 daemons in parallel (committed with this
  record), so a sweep takes as long as the slowest status call.
- **Message counts:** 0.85.0 clients log `sending offer` / `sending answer` at debug,
  so their journals give no send count. The signal-server's own counter of delivered
  messages is the count for this run; `report.py` now prints it for every run.

Data is in `data/run2-v085-off/`. Rebuild the table, with run 1 beside it, with:

    ops/netbird-loadtest/report.py \
      baseline=docs/measurements/netbird-load-test-2026-12/data/run1-baseline,docs/measurements/netbird-load-test-2026-12/data/run1-baseline \
      v085-off=docs/measurements/netbird-load-test-2026-12/data/run2-v085-off,docs/measurements/netbird-load-test-2026-12/data/run2-v085-off

**Results.**

| Metric | run 1 baseline (0.71.4) | run 2 (0.85.0) |
|---|---|---|
| warm: peers reaching the full mesh | 50 of 50 (median 138 s, p90 247 s) | 50 of 50 (median 137 s, p90 257 s) |
| warm / churn / quiet: peer pairs connected, % | 100.0 / 97.7 / 100.0 | 100.0 / 97.4 / 100.0 |
| warm / churn / quiet: connected pairs past a missed rekey, % | 0 / 0 / 0 | 0 / 0 / 0 |
| warm / churn / quiet: overlay ping loss, % | 0.0 / 2.4 / 0.0 | 0.0 / 6.3 / 0.0 |
| warm / churn / quiet: Signal in, Mbit/s | 0.1 / 0.2 / 0.0 | 0.1 / 0.2 / 0.0 |
| Messages the signal-server delivered, whole run | 39,590 | 39,487 |
| Signal bytes in per delivered message, whole run | 783 | 801 |
| Signal CPU, peak % of its 1 CPU / memory peak, MiB of 512 | 6 / 12.4 | 5 / 12.4 |
| Management CPU peak % / memory peak, MiB | 4 / 40.0 | 5 / 45.5 |
| Client log lines `failed to send` / `context deadline exceeded` | 0 / 28 | 7 / 30 |
| Uplink sent per peer, Mbit/s (cap 2); shaper drops | 0.1; 0 | 0.1; 0 |

**What it shows.**
- **0.85.0 with post-quantum off behaves as 0.71.4 does.** Every peer reaches the full
  mesh in the same time, connected pairs match in every phase, and no pair misses a
  rekey.
- **The 0.85.0 stack carries no more load.** Signal traffic and the signal-server's
  delivered messages are within 1 % of run 1, and 18 bytes more per message. Management
  peaks 5 MiB higher (45.5 against 40.0 MiB of 512); its CPU and the signal-server's stay
  under 6 %.
- **Churn ping loss is 45 of 711 pings, against 15 of 621.** 27 of the 45 were to or
  from a peer within 120 s of its down-up event, while it reconnects; connected pairs
  in churn match run 1. The pinged pairs are random and unseeded, so one run each does
  not separate the version from the pairs drawn.
- **goat's signal-server and the 0.85.0 management work with 0.85.0 clients
  unchanged.** The NetBird relay 0.85.0 (`relay.log`) accepted 132 client connections
  and refused none; 8 closed on a health-check timeout, 7 in churn and 1 22 s into quiet.

## Runs 3 and 4: NetBird 0.85.0 with ML-KEM, permissive and strict (2026-12-08)

**Question.** Step 4 of ADR 1303: at 50 peers with ML-KEM on, does the mesh form and
hold as in run 2, is every connected pair quantum-resistant, and what does the larger
key exchange cost Signal, management and the signal-server?

**Method.** As run 2 (same hosts, stack images, phases, churn seed 1 and 2 Mbit/s
uplinks), with these changes:
- **Peers:** run 3 `--pq-mlkem on` (`--enable-pq-mlkem`, permissive); run 4
  `--pq-mlkem strict` (adds `--pq-mlkem-strict`). Rosenpass off; the management
  account's ML-KEM mode is off, so each peer's own flag decides.
- **Message counts:** `signal-messages.tsv` counts the offers and answers each client
  received (`received offer` / `received answer`, logged at info), per 10 s.
- **Signal-server outcomes:** `report.py` prints each delivery outcome from
  `signal-metrics-final.txt`: delivered, dropped because the target peer's outbound
  buffer was full (`outbound_full`), and addressed to a peer not connected (`notfound`).

Data is in `data/run3-v085-pq-on/` and `data/run4-v085-pq-strict/`. Rebuild the
table, with run 2 beside it, with:

    ops/netbird-loadtest/report.py \
      v085-off=docs/measurements/netbird-load-test-2026-12/data/run2-v085-off,docs/measurements/netbird-load-test-2026-12/data/run2-v085-off \
      pq-on=docs/measurements/netbird-load-test-2026-12/data/run3-v085-pq-on,docs/measurements/netbird-load-test-2026-12/data/run3-v085-pq-on \
      pq-strict=docs/measurements/netbird-load-test-2026-12/data/run4-v085-pq-strict,docs/measurements/netbird-load-test-2026-12/data/run4-v085-pq-strict

**Results.**

| Metric | run 2 (ML-KEM off) | run 3 (permissive) | run 4 (strict) |
|---|---|---|---|
| warm: peers reaching the full mesh | 50 of 50 (median 137 s, p90 257 s) | 50 of 50 (median 140 s, p90 252 s) | 50 of 50 (median 138 s, p90 247 s) |
| warm / churn / quiet: peer pairs connected, % | 100.0 / 97.4 / 100.0 | 99.9 / 97.6 / 100.0 | 99.9 / 97.6 / 100.0 |
| warm / churn / quiet: connected pairs quantum-resistant, % | 0 / 0 / 0 | 99.8 / 99.9 / 100.0 | 99.7 / 100.0 / 100.0 |
| warm / churn / quiet: connected pairs past a missed rekey, % | 0 / 0 / 0 | 0.1 / 0.0 / 0.1 | 0.0 / 0.0 / 0.1 |
| warm / churn / quiet: overlay ping loss, % | 0.0 / 6.3 / 0.0 | 0.0 / 0.4 / 0.0 | 0.0 / 4.1 / 2.3 |
| Messages the signal-server delivered, whole run | 39,487 | 42,012 | 41,419 |
| Messages dropped, target's outbound buffer full | 6 | 5,887 | 4,703 |
| Signal bytes in per delivered message, whole run | 801 | 2,152 | 2,174 |
| Signal bytes in per offer or answer received, warm / churn / quiet | — | 3,095 / 3,688 / 3,092 | 3,075 / 3,670 / 2,932 |
| warm / churn / quiet: Signal in, Mbit/s | 0.1 / 0.2 / 0.0 | 0.1 / 0.7 / 0.0 | 0.1 / 0.7 / 0.0 |
| Signal CPU, peak % of its 1 CPU / memory peak, MiB of 512 | 5 / 12.4 | 7 / 12.2 | 7 / 12.0 |
| Management CPU peak % / memory peak, MiB | 5 / 45.5 | 4 / 46.1 | 5 / 46.4 |
| Client log lines `ResourceExhausted` / `failed to send` | 0 / 7 | 1,471 / 852 | 1,175 / 753 |
| Client log lines `WARN … pqkem` / `rekey failed` | — | 263 / 0 | 157 / 0 |

**What it shows.**
- **ML-KEM forms and holds the mesh as run 2 did.** Every peer reaches the full mesh in
  the same time, and connected pairs match in every phase.
- **Every connected pair is quantum-resistant** once its exchange completes: 100 % in
  quiet in both runs. The few pairs short of it in warm and churn had just connected.
- **Signal carries about 2.7 times the bytes per message.** An offer or answer with
  the ML-KEM key is about 3.1 KB in quiet, against 0.8 KB per message in run 2; Signal
  in peaks at 3.3 Mbit/s in churn. The signal-server stays at 7 % of its CPU and 12 MiB,
  and management is unchanged.
- **goat's signal-server drops 12.3 % and 10.2 % of messages in runs 3 and 4.** It holds 16
  messages per connected peer (`signal-server/internal/server/registry.go`) and drops a
  message when they are all still unsent. With ML-KEM, 5,887 and 4,703 messages were
  dropped this way, against 6 in run 2. Clients log the drop as `ResourceExhausted:
  peer outbound channel full` on an offer or on a KEM offer resent after both peers
  offered at once, and retry. The mesh still forms. The `WARN … pqkem` lines are
  `rekey attempt timed out, will retry next cycle`; no rekey failed.
- **Strict mode lost pings in quiet.** 2 of 87 probes in quiet (peers 28 to 31 at
  10 s and 37 to 47 at 289 s) lost all 3 pings, while every peer reported all 49 others
  connected. Permissive lost none in quiet.
- **Relay:** NetBird relay 0.85.0 accepted 132 and 133 client connections and refused
  none; 5 and 4 closed on a health-check timeout (run 2: 8).


## Run 5 and the 12-hour soak: mixed client versions, then ML-KEM under slow churn (2026-12-08)

**Question.** Run 5: with half the peers on 0.71.4 and half on 0.85.0 with ML-KEM on,
does the mesh still form, and which pairs are quantum-resistant? Soak: with every peer
on 0.85.0 and ML-KEM on, does the mesh hold for 12 hours of churn, and do the
signal-server and management stay flat?

**Method.** As runs 3 and 4 (same hosts, stack images, 2 Mbit/s uplinks, churn seed 1,
harness at `0a49263ad`), with these changes:
- **Run 5:** `--pq-mlkem on --mixed-client-version 0.71.4`: even-numbered peers run
  0.71.4, odd-numbered peers 0.85.0 with `--enable-pq-mlkem`. Phases as run 3 (warm
  300 s, churn 900 s with an event every 10 s, quiet 300 s).
- **Soak:** every peer 0.85.0 with `--pq-mlkem on`; warm 300 s, churn 42,000 s
  (11 h 40 min) with an event every 60 s, quiet 900 s.
- **Soak journal:** the peer host's journal is capped at 1 GiB and rotated out the soak's
  first hours before the end-of-run summary, so `signal-messages.tsv` and
  `journal-counts.tsv` for the soak are rebuilt, with the same `awk` and `grep` as
  `peers/run.sh`, from the journal exported from a cursor every 30 minutes during the run
  (20 contiguous chunks, first line at `t0`; 1,696,974 lines against 1,563,462 in the
  end-of-run summary).

Data is in `data/run5-v085-mixed/` and `data/soak-v085-pq-12h/`. Rebuild run 5's table with:

    ops/netbird-loadtest/report.py \
      mixed=docs/measurements/netbird-load-test-2026-12/data/run5-v085-mixed,docs/measurements/netbird-load-test-2026-12/data/run5-v085-mixed

The soak's per-peer samples (`peers.tsv`, 60,450 rows) and stack samples (`stack.tsv`,
6,309 rows) are not in this tree; `data/soak-v085-pq-12h/report.md` is the `report.py`
table built from the full record, and the other files of the record are here as for the
other runs.

**Results.**

| Metric | run 5 (0.71.4 + 0.85.0, ML-KEM on) | soak (0.85.0, ML-KEM on, 12 h) |
|---|---|---|
| warm: peers reaching the full mesh | 50 of 50 (median 137 s, p90 246 s) | 50 of 50 (median 137 s, p90 253 s) |
| warm / churn / quiet: peer pairs connected, % | 100.0 / 98.3 / 100.0 | 100.0 / 99.6 / 100.0 |
| warm / churn / quiet: connected pairs quantum-resistant, % | 24.5 / 24.5 / 24.5 | 99.8 / 100.0 / 100.0 |
| warm / churn / quiet: overlay ping loss, % | 1.2 / 3.4 / 0.0 | 0.0 / 0.7 / 0.0 |
| Messages the signal-server delivered, whole run | 41,055 | 328,044 |
| Messages dropped, target's outbound buffer full | 544 (1.3 %) | 27,124 (7.6 %) |
| Signal bytes in per offer or answer received, warm / churn | 2,195 / 1,827 | 3,100 / 3,631 |
| Signal CPU peak % / memory peak, MiB | 6 / 12.2 | 22 / 12.8 |
| Management CPU peak % / memory peak, MiB | 4 / 47.2 | 5 / 46.4 |
| Client log lines `ResourceExhausted` / `failed to send` | 136 / 60 | 6,778 / 5,807 |
| Client log lines `rekey attempt timed out` / `rekey failed` | 31 / 0 | 1,463 / 0 |
| Daemons found exited at a restart / `panic:` / `Main process exited` | 0 / 0 / 0 | 0 / 0 / 0 |

**What it shows.**
- **Mixed versions form the full mesh, and only 0.85.0 pairs are quantum-resistant.**
  24.5 % is 300 of the 1,225 pairs: exactly the pairs with both ends on 0.85.0. A pair
  with a 0.71.4 end falls back to X25519 without an error, as permissive mode is designed
  to.
- **The mesh held for 12 hours.** Connected pairs averaged 99.6 % through 692 churn
  events (227 down-up, 222 restart, 243 roam), every connected pair was quantum-resistant, no rekey failed, and no daemon
  exited or panicked.
- **Signal-server and management memory are flat.** In 2-hour windows the signal-server
  averaged 10.6 to 11.4 MiB and management 37.3 to 35.8 MiB from the first window to the
  last; the last window holds only the run's final 8.6 minutes.
- **goat's signal-server still drops messages for full outbound buffers** (16 messages
  per peer, `signal-server/internal/server/registry.go`): 7.6 % of messages in the soak,
  against 12.3 % and 10.2 % in runs 3 and 4 with six times the churn rate. Clients retry and the mesh
  forms; the buffer change is its own pull request with its own 50-peer run.

## Run 6: ML-KEM permissive with the 128-message, 256 KiB signal-server queue (2026-12-08)

**Question.** Runs 3 and 4 (#2761) dropped thousands of offers and answers at goat's signal-server because each peer's outbound queue held 16 messages. With the queue bounded at 128 messages and 256 KiB per peer, how many are dropped under the same load?

**Method.** As run 3: the same harness commit (`ops/netbird-loadtest/`, from #2761), 50 NetBird 0.85.0 clients with `--pq-mlkem on`, the 2 Mbit/s uplinks, seed 1 churn, the v0.85.0 management build and NetBird relay 0.85.0. The one change is the signal-server image, built from this pull request's `signal-server/` (`stack-versions.tsv`). The run 2 and run 3 columns below come from their records in #2761.

Data is in `data/run6-v085-pq-sigq/`. Rebuild the run 6 column with:

    ops/netbird-loadtest/report.py \
      run6=docs/measurements/netbird-load-test-2026-12/data/run6-v085-pq-sigq,docs/measurements/netbird-load-test-2026-12/data/run6-v085-pq-sigq

**Results.**

| Metric | run 2 (ML-KEM off, queue 16) | run 3 (permissive, queue 16) | run 6 (permissive, queue 128 / 256 KiB) |
|---|---|---|---|
| Messages dropped, target's queue full (`outbound_full`), whole run | 6 | 5,887 | 160 |
| Messages the signal-server delivered, whole run | 39,487 | 42,012 | 44,460 |
| Client log lines `ResourceExhausted` | 0 | 1,471 | 40 |
| Client log lines `failed to send` | 7 | 852 | 25 |
| Client log lines `WARN.*pqkem` / `rekey failed` | — | 263 / 0 | 156 / 0 |
| warm: peers reaching the full mesh (median / p90 s) | 50 of 50 (137 / 257) | 50 of 50 (140 / 252) | 50 of 50 (161 / 259) |
| warm / churn / quiet: peer pairs connected, % | 100.0 / 97.4 / 100.0 | 99.9 / 97.6 / 100.0 | 99.7 / 97.8 / 100.0 |
| warm / churn / quiet: connected pairs quantum-resistant, % | 0 / 0 / 0 | 99.8 / 99.9 / 100.0 | 99.9 / 100.0 / 100.0 |
| churn: overlay ping loss, % | 6.3 | 0.4 | 4.8 |
| churn: signal in, peak Mbit/s | 0.7 | 3.3 | 2.5 |
| Signal CPU peak % / memory peak, MiB of 512 | 5 / 12.4 | 7 / 12.2 | 7 / 12.2 |
| Management memory peak, MiB | 45.5 | 46.1 | 46.0 |

**What it shows.**
- **Drops fall from 5,887 to 160**, 97 % fewer than with the 16-message queue and above run 2's 6. All 160 are in churn, in four steps of the signal-server's counter (20, 64, 60, 16), each 4 to 26 s after a peer was taken down and brought up (peers 16, 46, 47 and 33). Warm, where every peer receives the join burst, and quiet drop none. That fits messages queued for a peer that is down; the counter does not name the target peer, so this is not confirmed per peer.
- **Clients see the same fall**: 40 `ResourceExhausted` lines against 1,471.
- **The mesh is as in run 3**: every peer reaches the full mesh, and pairs are connected and quantum-resistant at the same rates. The signal-server's memory peak is unchanged at 12.2 MiB of its 512 MiB.
- **Churn ping loss is 4.8 %**, between run 3's 0.4 % and run 2's 6.3 %. Ten random pings a sweep make this the noisiest row of the table.
