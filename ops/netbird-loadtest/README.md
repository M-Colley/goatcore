# NetBird load test

A reproducible run of about 50 NetBird peers against goat's management, signal
and relay, with scripted churn, for measuring what a NetBird change does to the
control plane before it reaches a goatnet. Design and run plan:
[docs/design/netbird-upgrade-and-mlkem.md](../../docs/design/netbird-upgrade-and-mlkem.md)
(step 2); decision: [ADR 1303](../../docs/adr/1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md).

## Shape

| Host | Runs | Script |
|---|---|---|
| stack host | Postgres (postgres-spock), goat signal-server, patched netbird-mgmt, NetBird relay, all at the pins of record (`pins.sh` reads `ops/pins/fleet-pins.yaml` and `ops/upstream/deps/netbird.yaml`), with the fleet's 1 CPU / 512 MiB limits on signal and management | `stack/run.sh` |
| peer host | N NetBird clients, one network namespace each on a bridge NATed out, one systemd unit each (journal capped at 1 GiB), kernel WireGuard, uplink shaped with `tc tbf`; the client version defaults to `version` in `ops/upstream/deps/netbird.yaml` (the source the management build uses), so a run of the client goatnets run today names it with `--client-version` | `peers/run.sh` |

The stack host makes a scratch account with mgmt-host-bootstrap, one group, one
policy between its members (`stack/seed-policy.sh`) and one reusable setup key,
and serves the key on port 8099. The peer host fetches it, runs the phases, and
serves `/state` on port 8099; `done` ends the stack side. Every value is
synthetic and generated per run. Both sides remove what they started.

## Phases and churn

| Phase | Default | What happens |
|---|---|---|
| warm | 300 s | every peer starts, 0.5 s apart; no churn |
| churn | 900 s | one event every 10 s, seeded: `netbird down` then `up` after 5–30 s, a roam to a new namespace address, or a daemon restart |
| quiet | 300 s | no churn |

## Records

| File | Side | Holds |
|---|---|---|
| `stack.tsv` | stack | every 5 s: signal and management CPU and memory, bytes in and out of each container, signal connected peers and federation forwards |
| `signal-metrics.tsv` | stack | every `signal_server_*` Prometheus sample |
| `peers.tsv` | peers | every 30 s per peer: connected peers, map size, oldest handshake, connected peers past a missed rekey, quantum-resistant peers, uplink bytes and shaper drops |
| `ping.tsv` | peers | 10 random overlay pairs per sample, 3 pings each |
| `events.tsv` | peers | every up and churn event |
| `signal-messages.tsv` | peers | offers and answers per 10 s, as the clients sent them (`sending offer` / `sending answer`, logged at debug from 0.85, so empty for those clients) and as they received them (`received offer` / `received answer`, logged at info by every version). The signal-server counts only messages it delivered (`signal_server_deliver_duration_seconds_count` in `signal-metrics-final.txt`) |
| `journal-counts.tsv` | peers | client log lines matching failure and message patterns, `WARN.*pqkem` (ML-KEM warnings) and `rekey failed` included |

`signal-messages.tsv` and `journal-counts.tsv` are built from the clients' journal
exported from a cursor every 600 s during the run (`--journal-every-s`), set at the
journal's last entry before the first client starts, and once more after quiet. The
peer host's journal is capped at 1 GiB, and on a run of hours it rotates out the first
hours before the run ends; the chunks keep the whole run.

`report.py label=<stack dir>,<peers dir> ...` prints one Markdown table, a
column per run, per phase: signal Mbit/s in and out, messages per
second as offers and answers sent and received, Signal bytes in per offer or answer, CPU and memory, time to first handshake,
time to the full mesh, connected pairs, missed rekeys, quantum resistance,
uplink use and drops, ping loss; and for the whole run, messages the signal-server delivered
and Signal bytes in per delivered message.

## Running

`submit.sh <job name> <goatcore commit> <stack addr> <peers addr> "<label>:<peers/run.sh options>;..."`
fills `jobs/stack-job.sh` and `jobs/peers-job.sh` and hands both to the job
relay named by `SUBMIT`. The two jobs must start together; each runs the listed runs one after another, and a run id keeps one run's setup key and state apart from the next. The commit must be
on GitHub; each job checks out only `ops/netbird-loadtest`, `ops/pins` and
`ops/upstream/deps`.

| Run | Peer options |
|---|---|
| smoke, every seam in minutes | `--peers 4 --warm-s 90 --churn-s 60 --quiet-s 30 --sample-s 15` |
| baseline | `--peers 50 --rosenpass off` |
| Rosenpass | `--peers 50 --rosenpass on` |
| ML-KEM, permissive | `--peers 50 --client-version 0.85.0 --pq-mlkem on` (`--enable-pq-mlkem`: ML-KEM with peers that run it, classical with the rest) |
| ML-KEM, strict | `--peers 50 --client-version 0.85.0 --pq-mlkem strict` (adds `--pq-mlkem-strict`: no traffic to a peer until the ML-KEM key with it exists) |
| mixed client versions | `--peers 50 --client-version 0.85.0 --pq-mlkem on --mixed-client-version 0.71.4` (even-numbered peers run 0.71.4 without the ML-KEM flags; ML-KEM pairs and classical pairs in one mesh) |
| a candidate client | add `--client-version X.Y.Z` and its tarball line in `client-sha256.txt` (copied from the release's checksums file; `peers/run.sh` runs `sha256sum -c` before extracting and refuses a version with no line); candidate images are exported at the top of the job script (`NETBIRD_MGMT_IMAGE` and the other variables `pins.sh` sets), each as `name@sha256:<digest>`, and `pins.sh` refuses any other reference |

Status: built. Recorded runs: `docs/measurements/netbird-load-test-2026-12/`.
