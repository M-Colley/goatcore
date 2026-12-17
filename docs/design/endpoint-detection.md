# Endpoint detection and response

| Field | Value |
|---|---|
| Status | Built: auditd with the STIG audit rules on every host (`goat-auditd`), the per-host capability measurement that sets each host's tier, the [containment runbook](../operations/edr-containment-runbook.md) that runs each rung of the response ladder with built commands, goat-logship's auditd source, and its default-off `runtime:falco`, `host:drift` and `edr:goat` sources with their OCSF transforms; the goat event schema (contract 1), `goat-edr`'s four adapters and event file writer (`crates/goat-edr/`), `goat-edr`'s deploy role, the SPIFFE-tagging component's kernel and user-space halves with a file as their SPIFFE source (`crates/goat-edr-sensor/`), the Falco role (`goat-falco`), the osquery role (`goat-osquery`), `goat-auditd`'s declaration of auditd to `goat-edr`, the sensor health timers of the three sensor roles, the alert rules and Endpoint detection dashboard, and goat-edr's release workflow (`.github/workflows/goat-edr-release.yml`, tag `goat-edr/v<version>`). Designed, not built: the Laurel role, the rule format and response interface (contracts 2 and 3), the identity resolver and rule engine, the response ladder's commands, the scenario library, the SPIFFE-tagging component's deploy role and its SPIRE source, and the Rust sensor's replacement of the existing sensors. The [Sequence](#sequence) orders the work |
| Canon | [ADR 1338](../adr/1338-endpoint-detection-runs-existing-sensors-behind-goat-contracts-and-a-goat-rust-sensor-replaces-them-on-measured-parity.md), amending [ADR 0800](../adr/0800-open-source-edr.md) |
| Code | Built: `ops/ansible/roles/goat-logship/` (`defaults/main.yml`, `templates/vector.yaml.j2`); `crates/goat-edr/` (`schema/goat.edr.event-v1.schema.json`, `src/falco.rs`, `src/auditd.rs`, `src/osquery.rs`, `src/goat_sensor.rs`, `src/main.rs`); `crates/goat-edr-sensor/`, `crates/goat-edr-sensor-common/`. `ops/ansible/roles/goat-edr/`, `ops/ansible/roles/goat-falco/`, `ops/ansible/roles/goat-osquery/`, `ops/compose/goat-obs/prometheus/rules/endpoint-detection.yml`. Designed homes: `ops/edr/rules/`, `tests/edr-scenarios/`, and an Ansible role for auditd with Laurel |
| Related | [deception-layer.md](deception-layer.md) · [observability-wide-events.md](observability-wide-events.md) · [operator-action-audit.md](operator-action-audit.md) · [ADR 1091](../adr/1091-quarantine-isolation-lane.md) · [ADR 1031](../adr/1031-credential-revocation-mesh-first-offboarding.md) · [ADR 1109](../adr/1109-fleet-management-dimension-and-pull-convergence.md) · [ADR 1331](../adr/1331-logs-reach-the-monitoring-hosts-over-the-site-lan-vector-to-vector-with-mutual-tls-on-spiffe-certificates.md) |

## What it is

Every Linux host on a goatnet runs sensors that record what processes do, and a goat layer that turns those records into findings about goat workloads. A finding names the workload by SPIFFE ID and the host by mesh peer, pages the on-call operator, and can lead to the host being isolated from the mesh and then revoked.

The sensors today are three existing open-source programs. The goat layer reads them only through three contracts that goat owns: an event schema, a rule format and a response interface. Because nothing above the contracts depends on a particular sensor, a goat sensor written in Rust can run beside the existing ones, be compared with them on the same host, and replace them one area at a time.

Detection, alerting and response all complete inside one site. No part of it reaches a vendor or another site.

## Parts and status

| Part | Job | Runs on | Status |
|---|---|---|---|
| Falco, modern eBPF probe | Emits process, file and network events from system calls. No kernel module | every Linux host whose kernel has readable BTF | The role: built (`ops/ansible/roles/goat-falco`, `goat-falco-deploy.yml`), off until a goatnet sets `goat_falco_enabled`. It installs Falco from its apt source (key pinned, mirrored by the site bundle), runs only `falco-modern-bpf.service`, loads goat's rule pack only (`templates/goat-rules.yaml.j2`; the unit's drop-in sets `rules_files` to it on Falco's command line, and the role's dry run checks that Falco reports loading that file alone), every rule tagged `detect-only`, no command line in alert output, with `rule_matching: all` so an event writes every rule it matches, keeps Falco's own rules (`falco_rules.yaml` from `falcosecurity/rules`, Apache-2.0) and the SigmaHQ Linux rules (Detection Rule License 1.1) in the repository as source material for goat's rules, vendored at the commits `rules-build/sources.yaml` pins and loaded on no host (`rules-build/build.py` converts the Sigma rules that map to Falco's system-call events into `rules-build/out/`, each keeping its author, and lists the rest with the reason in `rules-build/sigma/unmapped.yaml`), writes JSON lines to `/var/log/falco/events.json` naming the fields the Falco adapter reads, keeps falcoctl's rule follower masked, and writes `/etc/goat-edr/sensors.d/falco.json` (`goat-edr`'s sensor entry: name, version, path). `goat-edr` loads one configuration file and reads no directory itself: the `goat-edr` deploy role puts each `sensors.d` entry into that file. Its log directory `/var/log/falco` is root:root 0750: in stage 1 `goat-edr`, which runs as root, is the reader, and goat-logship ships `goat-edr`'s output (`edr:goat`), not Falco's file. Its health timer writes `goat_edr_sensor_unit_active{sensor="falco"}` to `goat_edr_sensor_falco.prom` for `EdrSensorStopped`: built. goat-logship source `runtime:falco`: built, default off; it reads Falco's file only once that directory grants a group goat-logship reads by (designed, not built) |
| auditd with Laurel | The kernel's audit record, independent of eBPF. Laurel writes one JSON line per event with the parent process attached | every Linux host | auditd source in goat-logship: built. `goat-edr`'s auditd adapter, reading auditd's own log: built. `goat-auditd` names that log for `goat-edr` in `/etc/goat-edr/sensors.d/auditd.json` and its health timer writes `goat_edr_sensor_unit_active{sensor="auditd",unit="auditd.service"}` to `goat_edr_sensor_auditd.prom` for `EdrSensorStopped`: built. Laurel: designed, not built |
| osquery, standalone | Host state on a schedule: listening ports, kernel modules, users, packages, file integrity of goat's configuration, processes whose executable is gone. No Fleet server | every Linux host | The role: built (`ops/ansible/roles/goat-osquery`, `goat-osquery-deploy.yml`), off until a goatnet sets `goat_osquery_enabled`. It installs osquery from its apt source (key pinned, mirrored by the site bundle), runs `osqueryd` standalone (filesystem configuration and logger, no distributed queries, extensions or event tables) with goat's differential pack `goat-host` (listening ports, kernel modules, users, authorized keys, sudoers, systemd units, cron, packages, setuid binaries, goat configuration files, processes with a deleted executable), writes results to `/var/log/osquery/osqueryd.results.log` (rotated by osquery), and writes `/etc/goat-edr/sensors.d/osquery.json` (`goat-edr`'s sensor entry: name, version, path). `goat-edr` loads one configuration file and reads no directory itself: the `goat-edr` deploy role puts each `sensors.d` entry into that file. A host whose measured tier is `no-btf` gets the reduced pack: no cron or setuid scan, longer intervals, lower watchdog limits. File integrity (`goat_config_files`: every regular file under `/etc/goat`, `/etc/goat-*`, `/etc/osquery`, `/etc/falco` and `/etc/audit`, by path, mode, owner and sha256, or by ctime and size in place of sha256 for a file others may not read (0600, 0640), so the event log carries no fingerprint of a credential; leaving out the rotating SVIDs under `/etc/goat-svid`) and `processes_binary_deleted` (a process in the host's mount namespace whose executable was deleted or replaced; a process in its own mount namespace, such as a systemd unit with `PrivateTmp` or `ProtectSystem`, what it starts, or a container, whose executable is missing from its own root, `/proc/<pid>/root`; measured with containers, a `pid: host` container and hardened units) run on both tiers, because a `no-btf` host has no Falco: a changed file is a removed and an added row, a new file an added row, a deleted file a removed row (measured on osquery 5.24.1). For a file others may not read, `ctime` and `size` are whole seconds and bytes, so a same-size write within the second a run read the file is not reported; the next change to the file, if there is one, is reported as that change. Its log directory `/var/log/osquery` is root:root 0750 and the results file 0600: in stage 1 `goat-edr`, which runs as root, is the reader, and goat-logship ships `goat-edr`'s output (`edr:goat`), not osquery's file. goat-logship source `host:drift`: built, default off; it reads osquery's results only once the directory and file grant a group goat-logship reads by (designed, not built) |
| Adapters | One per sensor. Renders the sensor's configuration from the rule pack, and translates the sensor's output into goat events | every Linux host, inside `goat-edr` | Translation for Falco, auditd, osquery and goat-edr-sensor: built (`crates/goat-edr/`, see [Adapters](#adapters)). Rendering sensor configuration from the rule pack: designed, not built |
| `goat-edr` | The goat layer on the host: adapters, enrichment, the rule engine. Writes goat events and findings to a file goat-logship reads | every Linux host | The adapters, the event file writer with per-sensor offsets, and the metrics textfile: built (`goat-edr run`). goat-logship source `edr:goat`: built, default off. Deploy role (`ops/ansible/roles/goat-edr`, `goat-edr-deploy.yml`): built; it installs a goatcore release `goat-edr/v<version>` pinned by each binary's digest, and reads the sensors from the files the sensor roles write in `/etc/goat-edr/sensors.d`. Identity resolver and rule engine: designed, not built |
| goat rule pack | Rules for goat's own surfaces, in the goat rule format | `ops/edr/rules/`, delivered as signed intent | Designed, not built. Until it is built, goat's rules are Falco rules in `goat-falco`'s pack ([ADR 1338 amendment 2](../adr/1338-endpoint-detection-runs-existing-sensors-behind-goat-contracts-and-a-goat-rust-sensor-replaces-them-on-measured-parity.md#amendment-2-2026-12-16--stage-1s-goat-rules-are-falco-rules-in-goat-falcos-pack)): six built; the catalogue in five areas, the review-by date and alert, and the container record that `goat-edr` joins: designed, not built |
| Correlation rules | Join findings with decoy hits and enrollment events for the same peer | the site's Prometheus and OpenObserve | Designed, not built |
| Alert rules and the Endpoint dashboard | `EdrFindingPage` pages an active rule's high or critical finding, once per new finding. `EdrAdapterStalled` pages a host whose `goat-edr` has stopped rewriting its metrics textfile. `EdrSensorStopped` pages a sensor whose unit has not been active for five minutes, and `EdrSensorCheckStalled` a sensor whose health timer has stopped writing. Alertmanager delivers them at once, grouped by site, peer and host. The Endpoint detection dashboard shows findings, each sensor's last event, and every host without runtime detection with its tier | the site's monitoring hosts: `ops/compose/goat-obs/prometheus/rules/endpoint-detection.yml`, the obs-host Alertmanager route, `gen-dashboards.py` | Built: `EdrAdapterStalled`, `EdrSensorStopped`, `EdrSensorCheckStalled` and the dashboard's sensor, tier and coverage panels, whose series come from `goat-edr` and its deploy role, the sensor roles' health timers (auditd, Falco and osquery) and the tier measurement. `EdrFindingPage` and the findings panels are built as rules and panels and read `goat_edr_findings_total`, which the rule engine writes: designed, not built, so until then they show no finding |
| Response ladder | Page, isolate, revoke, through the response interface | the site's management plane | Page path: built ([ADR 1168](../adr/1168-self-hosted-paging-and-automatic-oncall-enrolment.md)). Isolation move: built as `goat admin members move`, or a warrant `hold: quarantine` entry on a governed goatnet. Revoke of one peer: built as `goat admin peer cut`, then `spire-server agent ban` and `entry delete` on the site's SPIRE server; the owner's other peers are untouched. Revoking a principal everywhere is a separate decision outside the ladder: `goat admin onboard --revoke` ([ADR 1031](../adr/1031-credential-revocation-mesh-first-offboarding.md)). The [containment runbook](../operations/edr-containment-runbook.md): built. The interface and its commands: designed, not built |
| Scenario library and harness | Replayable attacks, run against each sensor set, with the detections compared | `tests/edr-scenarios/` | Designed, not built |
| Controlled exercises | Prove each detection works end to end: a platform admin starts a short run of harmless scenarios on named hosts, and a report shows each one seen or missed at every hop. On demand only, never scheduled ([ADR 1338 amendment 1](../adr/1338-endpoint-detection-runs-existing-sensors-behind-goat-contracts-and-a-goat-rust-sensor-replaces-them-on-measured-parity.md#amendment-1-2026-12-15--detection-is-proven-by-controlled-exercises-started-on-demand-only)) | the starter's workstation (runner), the site's monitoring hosts (verifier, report), the named hosts (scenarios) | Manifest, tag, window and run admission: built as a library (`crates/goat-edr/src/exercise.rs`). The runner, the verifier service, the routing, the scenarios and the panel: designed, not built |
| SPIFFE-tagging component | Stamps the SPIFFE ID on events inside the kernel | every Linux host, `crates/goat-edr-sensor/` | Both halves: built, with a SPIFFE map file as their source; `tests/live.sh` runs them as root on one kernel. The SPIRE source, the deploy role and the harness runs on each supported kernel: designed, not built. See [The SPIFFE-tagging component](#the-spiffe-tagging-component) |
| Tetragon | In-kernel enforcement on named services | named hosts | Not built; decided in its own ADR |

Events leave the host on the path that already exists: goat-logship to the Vector receiver on each of the site's monitoring hosts over mutual TLS on SPIFFE certificates, into OpenObserve; counters to Prometheus; pages through Alertmanager; the audit copy to the tamper-evident store ([ADR 1331](../adr/1331-logs-reach-the-monitoring-hosts-over-the-site-lan-vector-to-vector-with-mutual-tls-on-spiffe-certificates.md), [ADR 0815](../adr/0815-observability-stack.md), [ADR 0811](../adr/0811-audit-log-integrity.md)).

## How an event becomes a finding

A sensor writes a record in its own format. Its adapter translates the record into one goat event. `goat-edr` adds identity, evaluates the rule pack against the event, and writes the event and any finding. Everything after that is the existing log and alert path.

1. **Sensor to adapter.** Falco writes JSON lines to `/var/log/falco/events.json`. auditd writes its records to `/var/log/audit/audit.log`; Laurel, once deployed, writes JSON lines beside it. osquery writes differential results to `/var/log/osquery/osqueryd.results.log`. Each adapter tails its file.
2. **Translate.** The adapter emits a goat event (contract 1). A record it cannot translate is counted in `goat_edr_adapter_untranslated_total{sensor}` and kept in the `raw` field of a `kind: untranslated` event, so a sensor upgrade that changes a format shows as a number.
3. **Enrich.** `goat-edr` fills `workload` from the event's container or systemd unit, using the resolver described under [Identity on every event](#identity-on-every-event), and fills `host` from the host's own configuration.
4. **Evaluate.** The rule engine runs every active rule for the event's area (contract 2). A match produces a finding.
5. **Ship.** Events and findings are written as JSON lines under `/var/log/goat-edr/`. goat-logship reads them and maps a finding to OCSF class 2004 (Detection Finding), as its `falco_ocsf` transform does today. `goat-edr` writes `goat_edr_findings_total{rule,severity,mode,peer,tagged}` (`tagged`: see [Controlled exercises](#controlled-exercises)), one `goat_edr_peer_info{peer,mesh_address,site} 1` for its host, and one `goat_edr_sensor_last_event_timestamp_seconds{sensor}` per sensor to the node-exporter textfile directory. `mode` is the rule's mode when the finding was produced, so a rule moved from `detect-only` to `active` starts a new series and its earlier findings keep `detect-only`. The rule engine keeps each rule's finding counts in `goat-edr`'s state directory across restarts, and writes every loaded rule's series at 0 from its first poll: designed, not built, with the rule engine. So a finding is an increase of its series, which is what `EdrFindingPage` pages on.
6. **Correlate and page.** Prometheus rules on the monitoring hosts page on an increase of `goat_edr_findings_total{mode="active"}`; a `detect-only` finding is counted and never pages. The rules also join findings with decoy and enrollment series (see [Correlation](#correlation)).
7. **Respond.** An operator, paged, uses the response interface (contract 3).

**When a part stops.** Each sensor role installs a host systemd timer that writes, every 60 seconds, whether its sensor's unit is active: `goat_edr_sensor_unit_active{sensor,unit}` in `goat_edr_sensor_<sensor>.prom` in the node-exporter textfile directory: `goat-auditd`, `goat-falco` and `goat-osquery` each for its own sensor (each role's row above gives its status). `EdrSensorStopped` pages when it reads 0 for five minutes, and `EdrSensorCheckStalled` pages when that file is older than five minutes, because the timer stopped; neither needs `goat-edr` (both alerts built). A host that runs no instance of a sensor has no file for it, and nothing fires there. `goat-edr` rewrites its metrics textfile on every poll, whether or not a sensor wrote anything, so a file older than five minutes means `goat-edr` stopped or hung: `EdrAdapterStalled` pages it, from node-exporter's `node_textfile_mtime_seconds` (built). A sensor's `goat_edr_sensor_last_event_timestamp_seconds` is when `goat-edr` last read a record from it; a quiet host writes none (osquery logs differences, Falco logs matches), so that age is shown on the dashboard and never pages. A sensor that runs but stops writing is told apart from a quiet one by a heartbeat each sensor writes on a schedule (an osquery snapshot query, Falco's periodic metrics record), on which `EdrSensorSilent` pages per sensor: designed, not built. These alarms are apart from goat-logship's own, which watch the collector and its durable sink. A stopped `goat-edr` loses no sensor records while each sensor's log rotates at most once: each adapter keeps a file offset and resumes from it, in the current file or the one rotated copy it follows (`.1`). Reading copies rotated more than once (Falco's logrotate and osquery's own rotation keep seven): designed, not built. The sensors keep running without `goat-edr`, and goat-logship's direct auditd source continues to ship the audit record on its own.

## Contract 1: the goat event schema

One JSON object per event, identified as `goat.edr.event/v1`. Every sensor's output is translated into it, and nothing above an adapter reads a sensor's own format. Status: built. The schema is `crates/goat-edr/schema/goat.edr.event-v1.schema.json` (JSON Schema draft 7), and every adapter's output on recorded sensor lines validates against it in `crates/goat-edr/tests/adapters.rs`.

| Field | Type | Required | Content |
|---|---|---|---|
| `schema` | string | yes | `goat.edr.event/v1` |
| `id` | string | yes | ULID assigned by the adapter |
| `time` | string | yes | When the sensor observed the event; RFC 3339, UTC, nanoseconds where the sensor has them |
| `kind` | string | yes | `event`, or `untranslated` for a record the adapter could not read |
| `area` | string | for `kind: event` | `process`, `file`, `network`, `state` or `audit`; absent on an untranslated record |
| `action` | string | for `kind: event` | One of the actions listed for the area, below; absent on an untranslated record |
| `severity` | string | no | The sensor's own rating of the record: `info`, `low`, `medium`, `high` or `critical`. A finding's severity comes from its rule, not from this field |
| `sensor.name` | string | yes | `falco`, `auditd`, `osquery` or `goat-sensor` |
| `sensor.version` | string | yes | The sensor's version |
| `sensor.adapter` | string | yes | The adapter's version, raised when a mapping changes what an adapter emits for the same record and with every action added to the schema: `1` before goat-edr 0.1.2, `2` from 0.1.2 (the `audit` actions `bpf_load` to `app_report`, and `audit.result`). Adapter `1` covers 0.1.0 and 0.1.1: 0.1.1 translated more auditd records without raising it, and the two releases' schema files are identical, so a strict reader of adapter `1` may use either |
| `host.id` | string | yes | The host's name in the deployment's configuration |
| `host.site` | string | yes | The site's name |
| `host.peer` | string | yes | The host's mesh peer name |
| `host.mesh_address` | string | yes | The host's mesh address; the join key with decoy touches |
| `host.kernel` | string | yes | `uname -r` |
| `workload.spiffe_id` | string | no | The workload's SPIFFE ID; absent for a process outside every registered workload |
| `workload.service` | string | no | The goat service name |
| `workload.container_id` | string | no | Container ID |
| `workload.unit` | string | no | systemd unit |
| `workload.cgroup_id` | integer | no | cgroup v2 ID |
| `workload.identity_source` | string | yes | `kernel` (stamped at the event), `resolver` (looked up afterwards) or `none` |
| `process.pid` | integer | for `process`, `file`, `network` | The process |
| `process.start_time` | string | no | With the PID, identifies a process without ambiguity after PID reuse; absent when the sensor does not give it (auditd does not) |
| `process.exe` | string | for `process` | Executable path |
| `process.args` | array | no | Arguments, truncated at 4096 bytes in total |
| `process.uid`, `process.euid` | integer | for `process` | Real and effective user |
| `process.parent.pid`, `process.parent.exe` | integer, string | for `process` | The parent |
| `file.path`, `file.flags` | string, array | for `file` | Path; `read`, `write`, `create`, `truncate` |
| `network.direction` | string | for `network` | `outbound`, `inbound` or `listen` |
| `network.protocol` | string | for `network` | `tcp` or `udp` |
| `network.local`, `network.remote` | object | for `network` | `{address, port}` each |
| `state.table`, `state.change`, `state.row` | string, string, object | for `state` | osquery table, `added` or `removed`, the row |
| `audit.type`, `audit.key` | string | for `audit` | Audit record type and the rule key that selected it |
| `audit.result` | string | no | `success` or `failed`, from the record's `res` or `success` field |
| `audit.bpf_prog_id` | integer | no | `bpf_load`, `bpf_unload`: the eBPF program's id |
| `audit.unit` | string | no | `service_start`, `service_stop`: the systemd unit |
| `audit.message` | string | no | `app_report`: the application's message, at most 1 KiB |
| `raw` | object | for `kind: untranslated` | The sensor's record, at most 8 KiB serialised; a larger record is replaced by `{"dropped_bytes": <size>}` |

Actions by area:

| Area | Actions |
|---|---|
| `process` | `exec`, `exit`, `setuid`, `ptrace`, `module_load` |
| `file` | `open`, `rename`, `unlink`, `chmod`, `chown` |
| `network` | `connect`, `accept`, `listen` |
| `state` | `changed` |
| `audit` | `login`, `privilege`, `config_change`, `audit_config`, `bpf_load`, `bpf_unload`, `service_start`, `service_stop`, `app_report` |

Rules for the schema:

- A field added to `v1` is optional and a reader ignores fields it does not know. Removing or redefining a field makes `v2`, and an adapter may emit both during a change.
- An `action` value may be added to an area in `v1`. A reader that does not know an action treats the event as its area's fallback (goat-logship gives an `audit` action it does not name class 5019). Adding an action raises `sensor.adapter`, so a reader that validates strictly chooses the schema file by the event's `sensor.adapter`: the file from the first goat-edr release that wrote that adapter version, or a later one.
- The same occurrence seen by two sensors is two events with different `sensor.name`. They are never merged, because the harness compares them.
- The schema is a JSON Schema file in `crates/goat-edr/schema/`, and every adapter's output is validated against it in that adapter's tests.

### Adapters

Each adapter reads its sensor's file one line at a time and emits goat events with `workload.identity_source: none` and the container ID where the sensor gives it (goat-edr-sensor's adapter: `kernel` when the record carries a SPIFFE ID); the identity resolver that fills the rest is designed, not built. A record an adapter cannot read becomes a `kind: untranslated` event and adds one to `goat_edr_adapter_untranslated_total{sensor}`.

| Sensor | Reads | Becomes |
|---|---|---|
| Falco | JSON lines (`json_output: true`); `time` when it is RFC 3339 UTC, else `evt.time`; `priority` as `severity` (Emergency, Alert, Critical: `critical`; Error: `high`; Warning: `medium`; Notice: `low`; Informational, Debug: `info`) | By `evt.type`: `execve*` exec, `procexit` exit, `setuid*`, `ptrace`, `*init_module` module_load (area `process`); `open*`, `creat`, `rename*`, `unlink*`, `*chmod*`, `*chown*` (area `file`); `connect`, `accept*`, `listen` (area `network`). The `output_fields` it reads, which the rules' output strings must name, are listed in `crates/goat-edr/src/falco.rs` |
| auditd | auditd's own log, RAW or ENRICHED; the records of each event grouped by their `msg=audit(<time>:<serial>)`, interleaved events held apart, until `EOE`, 64 lines with no record of that serial, or a flush | A mapped system call (by number, x86_64 and aarch64) as a `process` or `file` event with arguments from the event's `EXECVE` records (spread over several, and a long argument cut into parts, joined; with no `argc` in the first, or fewer arguments than it counts, the event is untranslated) and the path from `PATH` and `CWD`; another system call whose goat-auditd rule key is known as an `audit` event (`logins`: login; `privileged-*`, `execpriv`, `privilege_modification`, `maintenance`, `container_cli`: privilege; account, permission, deletion, module and container engine (`container_engine`, `container_config`, `container_storage`) keys: config_change; a test holds every key in the role's defaults to an action); otherwise the group's first record of a mapped type: `USER_LOGIN`, `USER_LOGOUT`, `USER_AUTH`, `USER_ERR`, `LOGIN` and PAM's `USER_ACCT`, `USER_START`, `USER_END`, `CRED_ACQ`, `CRED_REFR`, `CRED_DISP` login, `USER_CMD` privilege, `CONFIG_CHANGE` and auditd's `DAEMON_*` audit_config, account management records config_change, also when the record comes with the `SYSCALL` that made it. `BPF` (by its `op`) bpf_load or bpf_unload with `audit.bpf_prog_id`, `SERVICE_START` and `SERVICE_STOP` service_start and service_stop with `audit.unit`, and an application's `TRUSTED_APP` record app_report with `audit.message` (its `msg`, at most 1 KiB). Every event carries `audit.type` and `audit.key`, and `audit.result` (`success` or `failed`) where the record has `res` or `success` |
| osquery | The results log: differential lines and batched `diffResults` | One `state`/`changed` event per added or removed row; a snapshot line is untranslated |
| goat-sensor | goat-edr-sensor's record lines (`/var/log/goat-edr-sensor/records.jsonl`); `time_ns` as `time` | `exec`, `exit` (area `process`), `open` (area `file`), `connect` outbound and `accept` inbound TCP (area `network`), with the record's `spiffe_id` as `workload.spiffe_id` and `identity_source: kernel`; see [The record line and its adapter](#the-spiffe-tagging-component) |

`goat-edr run --config <file>` tails each configured file, keeps each sensor's inode and byte offsets in its state directory so a restart resumes where it stopped (a record an adapter still holds is read again, not lost, no event is written twice, and the lines skipped still count toward a held record's 64), reads a rotated file to its end before it moves to the new one (after a restart it finds the old file by its inode at `<path>.1`), reads a truncated file from its start, appends events to `/var/log/goat-edr/events.jsonl` (created `0640`; at every poll an existing file loses any access for others and group write, and keeps group read only when its group is not root, so a shipper reads it by its log group; a directory goat-edr creates itself is `0700`, one the deploy role made is left as it is; a failed write rolled back so every line is whole), and writes `goat_edr_adapter_untranslated_total` and `goat_edr_sensor_last_event_timestamp_seconds` to the node-exporter textfile directory. A configuration it refuses stops it with `X-EDR-001`. The deploy role (`ops/ansible/roles/goat-edr`) installs the pinned release, renders that configuration with the host's mesh peer and address from `netbird status` and the sensors listed in `/etc/goat-edr/sensors.d` (one `{name, version, path}` file per sensor, written by each sensor role), and runs `goat-edr.service` as root with no capabilities and no network, writing only its state, its event file and the textfile. The role creates the event file's directory setgid to `goat_edr_log_group` (default `adm`) and the file `0640`, because goat-logship reads each log by its group; logrotate recreates the file the same way. goat-logship's `logship_source_goat_edr` (default off) ships that file, mapping each event to an OCSF class by its area with the goat event whole in `unmapped`, tagged `edr:goat`.

Example, as the Falco adapter would emit it on the synthetic goatnet `zagros`:

```json
{
  "schema": "goat.edr.event/v1",
  "id": "01JEX4MP1E0000000000000000",
  "time": "2026-01-01T00:00:00.000000000Z",
  "kind": "event",
  "area": "file",
  "action": "open",
  "sensor": {"name": "falco", "version": "0.45.0", "adapter": "2"},
  "host": {"id": "zagros-core-01", "site": "zagros-a", "peer": "zagros-core-01",
           "mesh_address": "100.127.0.10", "kernel": "6.8.0-generic"},
  "workload": {"spiffe_id": "spiffe://zagros.example.org/svc/portal",
               "service": "portal", "container_id": "3f2a9c1d0b7e",
               "identity_source": "resolver"},
  "process": {"pid": 4211, "start_time": "2026-01-01T00:00:00Z"},
  "file": {"path": "/run/spire/agent.sock", "flags": ["read", "write"]}
}
```

## Contract 2: the goat rule format

A rule is a YAML document, identified as `goat.edr.rule/v1`, that matches goat events and produces a finding. The goat layer runs it; no detection logic is written in a sensor's own language. Status: designed, not built.

```yaml
schema: goat.edr.rule/v1
id: spire-socket-foreign-open
title: A process outside the declared workloads opened the SPIRE agent socket
area: file
match:
  all:
    - action: {eq: open}
    - file.path: {in: "@spire_agent_sockets"}
unless:
  any:
    - workload.service: {in: "@spire_socket_clients"}
severity: high
response: page
mode: detect-only
references: [ADR-1302]
tests:
  fire: [events/spire-socket-foreign-open.fire.jsonl]
  quiet: [events/spire-socket-foreign-open.quiet.jsonl]
```

| Key | Content |
|---|---|
| `id` | Stable, kebab-case, unique in the pack. It is the `rule` label on every series and the name a scenario expects |
| `area` | The event area the rule reads. A rule reads one area |
| `match`, `unless` | Trees of `all`, `any` and `not` over field conditions. A finding is produced when `match` holds and `unless` does not |
| Condition operators | `eq`, `in`, `prefix`, `glob`, `cidr`, `exists`. No regular expressions and no scripting in `v1` |
| `"@name"` | A list supplied by the deployment's configuration. The pack names roles; the deployment supplies paths, service names, decoy locations and a co-resident tool's process names. A rule that references a list the deployment has not supplied stops `goat-edr` at load with an error from `ops/errors/catalog.yaml` |
| `count` | Optional `{at_least: N, within: 60s, by: [field, ...]}`: the rule fires when N matching events share the `by` fields inside the window |
| `severity` | `low`, `medium`, `high` or `critical` |
| `response` | The highest ladder rung the finding may be used to justify: `record`, `page` or `isolate`. It authorizes nothing by itself |
| `mode` | `detect-only` (the finding is recorded and counted, and does not page) or `active`. Every new rule ships `detect-only` and is made `active` by a reviewed change |
| `tests` | Recorded goat events that must fire the rule and recorded events that must not. A rule without both is refused by the pack's check |

A finding is a goat event's identifying fields plus `rule`, `severity`, `response`, `mode` and the `id` of each event that matched.

**What each adapter does with the pack.** A sensor emits only what it is configured to watch, so each adapter has a second half: it renders its sensor's configuration from the pack and the deployment's lists. The Falco adapter renders a Falco rules file that contains only emit rules (every `exec`, every `open` under the paths the pack names, every `connect` and `listen`) with a fixed JSON output. The auditd adapter renders `/etc/audit/rules.d/50-goat.rules`. The osquery adapter renders the query schedule. A person never edits those files, and a rule that needs an event no adapter can supply fails the pack's check.

**Delivery.** The pack and the deployment's lists reach a host as signed, pulled intent ([ADR 1109](../adr/1109-fleet-management-dimension-and-pull-convergence.md)). `goat-edr` loads a new pack only when every rule parses and every list resolves, and keeps the previous pack otherwise.

**The first pack.** Rules for: a process outside the declared workloads opening the SPIRE agent socket; a read of the mesh private key or a service key by an undeclared process; a shell or package manager starting inside a data-router, identity or database container; a write under the deployed compose or Quadlet tree outside a deploy; an outbound connection from a service that declares none; an open of a planted decoy file; a kernel module load; a new listening port; a change to the audit configuration; the disappearance of a sensor or of a co-resident tool's process.

## Contract 3: the response interface

The response interface is the one way a finding leads to action on a peer. It has four operations, each recorded, and each executed by the site's own management plane so that it works with the site cut off. Status: the underlying page, group move and peer cut are built, and the [containment runbook](../operations/edr-containment-runbook.md) runs each rung with them; the interface, its record and its commands are designed, not built.

| Operation | Effect | Reversible | Who may request it | Executed by |
|---|---|---|---|---|
| `page` | Pages the on-call operator with the finding | n/a | The alert rules, for an `active` rule | Alertmanager ([ADR 1168](../adr/1168-self-hosted-paging-and-automatic-oncall-enrolment.md)) |
| `isolate` | Moves the peer into `<PREFIX>-QUARANTINED` and out of every other group. The peer keeps only the reach [ADR 1091](../adr/1091-quarantine-isolation-lane.md) leaves it | Yes | An operator | The membership transfer engine ([ADR 1088](../adr/1088-membership-transfer-engine.md)); today `goat admin members move --from <group> --to QUARANTINED --handle <peer> --strip-others --apply`, or on a goatnet governed by warrant the `hold: quarantine` entry that `--write-entry` writes, applied by the converger |
| `release` | Restores the groups recorded at `isolate` | n/a | An operator | The same engine; on a governed goatnet, the revert of the hold entry |
| `revoke` | Removes this one peer from the mesh, bans its host's SPIRE agent and deletes the workload entries registered under that agent. Other peers of the same owner are untouched | By a fresh enrollment | An operator | `goat admin peer cut <peer>`, then `spire-server agent ban` and `entry delete` on the site's SPIRE server |

The request and the result are one record, `goat.edr.response/v1`:

| Field | Content |
|---|---|
| `id` | ULID of the response |
| `operation` | `page`, `isolate`, `release` or `revoke` |
| `peer` | The mesh peer acted on |
| `findings` | The `id` of each finding the operation answers; at least one for `page`, `isolate` and `revoke`. A repeated `isolate` of an isolated peer appends to the open record's list |
| `rule` | The finding's rule |
| `requested_by` | The operator's identity, or the alert rule's name for `page` |
| `reason` | Free text; required for `isolate` and `revoke` |
| `prior_groups` | Written when an `isolate` is requested, before any group changes. A `release` copies it from the open isolation record when requested. A retry copies it from the record it retries |
| `retry_of` | For a retry, the `id` of the failed record it repeats |
| `state` | `requested`, `done`, `failed` or `superseded`, with `error` when failed and the operator's reason when superseded |
| `time` | When the state was written |

Rules for the interface:

- `isolate` is refused when the finding's rule carries `response: record` or `response: page`, unless the operator passes an explicit override that is written into `reason`.
- A peer's open isolation is its newest `isolate` record in state `done` with no later `release` in state `done`. `isolate` on a peer with an open isolation appends the finding to that record and re-asserts quarantine: when the peer's groups are anything other than `QUARANTINED` and `All`, it removes the others before it reports `done`. A `release` that fails part way is recorded `failed` and leaves the isolation open, so the next `isolate` restores quarantine instead of trusting the record. `release` on a peer with none is refused. After a release, a new `isolate` opens a new record.
- A `failed` record is never returned for a new request. An `isolate` on a peer whose newest `isolate` record is `failed`, with no `done` `isolate` after it, is a retry of that record: `goat edr respond isolate` writes it with `retry_of` set to that record, without an extra argument, so it inherits that record's `prior_groups` instead of reading groups the failed attempt may already have removed. A `release` on a peer whose newest `release` is `failed` is a retry of it in the same way. When the peer's groups were changed by other means after a failed `isolate`, so that its snapshot no longer describes the peer, the operator reconciles the groups and marks the failed record `superseded` with a reason; the next `isolate` then opens a new record from the current groups. A retry is a new record with `retry_of` set. It takes `prior_groups` from the record it retries, so every retry of a `release` uses the snapshot the release copied from the open isolation record. Only the `isolate` that opens an isolation record reads the peer's current groups into `prior_groups`; a `release` and every retry use a saved snapshot, never the current groups, which a partial failure may already have stripped. A retry reconciles the peer's groups rather than trusting the destination, toward the state its operation promises. An `isolate` retry removes every group other than `QUARANTINED` and `All` and reports `done` only when none is left. A `release` retry adds back every group in `prior_groups` the peer lacks, then removes `QUARANTINED`, and reports `done` only when the peer's groups equal `prior_groups`; until then the isolation stays open. `goat admin members move` today treats a peer already in the destination as done and strips nothing, so `goat edr respond` must not rely on it to finish a partial move.
- Every operation writes the record to the audit store and emits an `OperatorActionV1` ([operator-action-audit.md](operator-action-audit.md)).
- An account with administrative rights is never isolated; it is revoked and rotated, as ADR 1091 requires.
- `revoke` acts on one peer. Ending a person's or system's access everywhere is `goat admin onboard <handle> --revoke` ([ADR 1031](../adr/1031-credential-revocation-mesh-first-offboarding.md)), which cuts every peer the handle holds. It is a separate decision, outside the interface, and the operator names every one of those peers before running it.
- Automatic isolation is not part of `v1`. ADR 1091 keeps quarantine operator-driven; a change to that is a new ADR.

The commands, designed: `goat edr respond isolate <peer> --finding <id> --reason <text>`, `goat edr respond release <peer>`, `goat edr respond supersede <record id> --reason <text>`, `goat edr respond revoke <peer> --finding <id> --reason <text>`, and `goat edr responses [--peer <peer>] [--json]`. Each is a thin caller of the built commands in the table, except `supersede`, which changes no group and writes only the record.

## Identity on every event

An event from a stock sensor names a process and a container. `goat-edr` adds the workload's SPIFFE ID, so a finding reads as "the portal workload at this site opened the SPIRE socket" and joins to fabric audit events for the same identity. Status: designed, not built.

**The resolver.** One Rust module in `crates/goat-edr/` answers "which SPIFFE ID does this process run as". It asks the site's SPIRE agent, through the agent's Delegated Identity API on its admin socket, for the identities SPIRE's workload attestation gives a process ID. The agent applies the same attestors it uses for the Workload API (on goat hosts, the `docker` attestor matching compose-service labels, `ops/ansible/roles/spire/templates/agent.conf.j2`), so the answer is SPIRE's own and not a second copy of the registration entries. `goat-edr` is named in the agent's `authorized_delegates`. Results are cached by cgroup ID and dropped when the cgroup is removed.

**Enrichment in user space (first).** For an event from Falco, auditd or osquery, `goat-edr` takes the event's process, finds its cgroup, and asks the resolver. The event gets `identity_source: resolver`. A process that exits before the lookup resolves through the cache when its cgroup has been seen, and is otherwise `identity_source: none`; `goat_edr_unresolved_total{sensor}` counts those.

**Tagging in the kernel (later).** The SPIFFE-tagging component removes that race by stamping identity at the event. It is described next.

## The SPIFFE-tagging component

The first clean-room Rust code in the kernel path is a small sensor that emits process, network and file events already stamped with the workload's SPIFFE ID. It runs beside Falco, emits goat events through its own adapter, and replaces nothing when it is added. Status: both halves and the adapter built, with a SPIFFE map file as the source; the SPIRE source, a deploy role and harness runs: designed, not built.

**Two halves, in `crates/goat-edr-sensor/`.**

| Half | What it does |
|---|---|
| User space (Rust, Apache-2.0) | Watches cgroup creation and removal under `/sys/fs/cgroup` (inotify on each cgroup directory, each watched before its children are read, so a cgroup created during start-up is not missed; a full inotify queue rescans the tree), and refuses a `cgroup_root` that is not on a cgroup v2 file system (`X-EDR-002`). For a new cgroup it asks its SPIFFE source for the cgroup's SPIFFE ID and writes `cgroup ID → SPIFFE ID` into a BPF map; it removes the entry when the cgroup is removed. Built source: a JSON file of cgroup path prefixes and SPIFFE IDs, the longest prefix winning. The SPIRE source, through the agent's Delegated Identity API and shared with the resolver: designed, not built. It reads the kernel struct member offsets the programs need from the running kernel's BTF, loads the eBPF programs, reads their ring buffer and appends one JSON line per record to `/var/log/goat-edr-sensor/records.jsonl`, which `goat-edr` reads as sensor `goat-sensor` |
| Kernel (Rust with Aya, GPL-compatible dual license) | On each hooked event, reads the current cgroup ID with `bpf_get_current_cgroup_id()`, looks it up in the map, and copies the SPIFFE ID into the event record before submitting it to the ring buffer |

**The map.** `SPIFFE_BY_CGROUP` is a BPF hash map pinned under `/sys/fs/bpf/goat/`. Key: the 64-bit cgroup v2 ID. Value: a length and 254 bytes of SPIFFE ID. A SPIFFE ID longer than 254 bytes is refused when the SPIFFE map file is read (`X-EDR-002`), and at write time, counted in `goat_edr_sensor_spiffe_map_refused_total{reason="too_long"}`. The map holds 16 384 entries; a full map is counted in `{reason="full"}`, and the refused cgroup waits: each removal that frees an entry inserts the next waiting one whose directory still exists and that is not already mapped. The alarm for a full map is designed, not built. Only the user-space half writes it, and on start it rewrites the pinned map from the cgroup tree. It inserts an entry with `BPF_NOEXIST` and never replaces one, and deletes one only after its cgroup's directory is removed, which the kernel allows only once no task is in the cgroup: so no hook is copying from an element that a write frees or reuses.

**Hooks, first version.** All are tracing attachments. None can block or change a call, and none uses fanotify or the LSM enforcement hooks.

| Area | Attachment | Event |
|---|---|---|
| process | tracepoints `sched_process_exec` and `sched_process_exit` | `exec`; `exit` when the process's last thread exits (`signal_struct.live` reaches 0), even if the thread group leader exited first. When BTF lacks the `task_struct.signal` or `signal_struct.live` member, or the read fails, the leader's exit stands for the process, so a leader that exits before a worker thread is reported then |
| network | `fexit` on `tcp_connect` and `inet_csk_accept` | `connect`, `accept` |
| file | `fentry` on `security_file_open`, filtered in the kernel by a second map of watched inodes that user space fills from the rule pack's paths | `open` |

**The record line and its adapter.** Each record is one JSON object: `time_ns`, `kind` (`exec`, `exit`, `open`, `connect`, `accept`), `pid`, `ppid` where read, `uid`, `comm`, `cgroup_id`, `spiffe_id` when the cgroup has a map entry, and by kind `exe`, `path` and `flags`, or `local` and `remote`; `exec` and `exit` carry `exec_id`, the low 32 bits of the task's `self_exec_id`, which each exec increments. `goat-edr`'s `goat-sensor` adapter maps them to `process`/`exec` and `exit`, `file`/`open`, and `network`/`connect` (outbound TCP) and `accept` (inbound TCP); it sets `workload.cgroup_id`, and `spiffe_id` with `identity_source: kernel` when the record has one. An `exit` names the file of the process's `exec`, which the adapter remembers for up to 65 536 processes; an `exit` with no remembered `exec`, or whose `exec_id` differs from the remembered `exec`'s (an exec between them was dropped), is untranslated. A `spiffe_id` with an empty trust domain is not an identity. The metrics go to `goat_edr_goat_sensor.prom` in the node-exporter textfile directory: records and drops per area, unreadable records, map refusals, map entries and cgroup watch failures (`goat_edr_sensor_cgroup_watch_errors_total{reason}`: `add_watch`, `queue_overflow`, `unreadable`). They are also written when SIGTERM or SIGINT stops the sensor.

**Failure modes.**

| Condition | Behavior |
|---|---|
| The event's cgroup has no map entry (a process outside every workload, or a cgroup created in the last moments) | The event is emitted with an empty identity; the adapter asks the resolver and marks it `resolver` or `none` |
| The ring buffer is full | The kernel half increments a per-CPU drop counter; user space exports `goat_edr_sensor_dropped_total{area}`. A drop is never silent |
| The user-space half exits | The programs detach with it; the pinned map stays and the next start reconciles it. A deploy role's health timer, as each other sensor role has, would page `EdrSensorStopped` for `goat-sensor`: designed, not built, with the role. Falco, auditd and osquery are unaffected |
| inotify refuses a watch (`max_user_watches`), its queue overflows, or a cgroup directory cannot be read | Counted in `goat_edr_sensor_cgroup_watch_errors_total{reason}` and named on standard error. A refused watch hides the cgroups created inside that directory; the cgroup itself is still mapped. An overflow is also named on standard error and rescans the tree, adding what is new and removing each mapped cgroup, watched or not, whose directory is missing or is another directory; a directory that cannot be read keeps its entry |
| The kernel refuses a program at load | The component exits with `X-EDR-003`, naming the program and the kernel release; the host keeps its other sensors |
| The SPIRE agent is unreachable | New cgroups stay unmapped and are counted; existing entries stay valid. With the built file source, a cgroup the file does not name stays unmapped and its events carry `identity_source: none` |

**Requirements on the host.** cgroup v2, BTF, and a kernel that allows `fentry` attachments: the kernels of Ubuntu 22.04 and 24.04, including the FIPS flavor, and Debian 13. A watched path must be on a file system whose `stat` device number is its superblock's `s_dev`, as on ext4 and xfs: on a btrfs subvolume or overlayfs they can differ, and opens of that file are not reported. Each supported kernel is in the harness's matrix before the component ships for it.

**Clean-room.** The component is written from kernel and Aya documentation. No code is taken from another sensor.

## Correlation

Two weak signals about one peer inside a window become one page. Correlation runs on the site's monitoring hosts as alert rules over series that already exist or that `goat-edr` adds; it needs no new store. Status: designed, not built.

| Joined signals | Join key | Result |
|---|---|---|
| A finding and a decoy touch (`goat_decoy_source_touches_total{source,kind}`, [deception-layer.md](deception-layer.md)) | `goat_edr_findings_total` joined to `goat_edr_peer_info` on `peer` for `mesh_address`, which equals the touch's `source` | One critical page naming the rule, the peer, its mesh address and the decoy's `kind`. No series carries both a source and a decoy name, so the page links the touch records in the responder host's journal, which do. A source counted as `other` does not join, and the two signals page apart |
| A finding and an enrollment anomaly (the admit-audit series behind `ops/compose/mgmt-host/monitoring/rules/admit-ioc.yml`) | site, inside the alert window | One page naming both |
| Two or more distinct rules firing for one peer inside ten minutes | `peer` | One page at the highest severity among them |

Alertmanager groups by `peer`, so a correlated page replaces its parts instead of adding to them.

## The differential-test harness

The harness runs the same attack against two sensor sets on the same host and compares what each detected. It is how a rule is proven to fire, how a sensor is proven to see, and the only evidence on which a sensor is retired. The existing sensors are the oracle. Status: designed, not built.

**A scenario** is a directory under `tests/edr-scenarios/<id>/`:

| File | Content |
|---|---|
| `scenario.yaml` | `id`, `area`, the technique it rehearses, the services it needs running, and `expect`: the rule ids that must fire and the event fields that must be present |
| `run.sh` | The attack, as a script that is safe to run on a disposable host and leaves it as it found it |
| `benign.sh` | Optional: ordinary activity that resembles the attack and must produce no finding |

**Two levels of test.**

| Level | What runs | What it proves | Where |
|---|---|---|---|
| Replay | Recorded goat events are fed to the rule engine. No kernel and no sensor | Each rule fires on its `fire` events and stays quiet on its `quiet` events | CI, on every change to the pack or the engine; seconds |
| Live | Each scenario's `run.sh` on a disposable VM that runs both sensor sets. The harness collects goat events and findings for the scenario's window, split by `sensor.name` | What each sensor set sees and detects | One VM per supported kernel and architecture |

**What a live run records**, per scenario and per sensor set:

| Measure | Definition |
|---|---|
| Detected | Every rule in `expect` fired from that sensor set's events |
| Completeness | The share of expected event fields present, including `workload.spiffe_id` |
| Latency | Time from the scenario's marked start to the first matching event |
| Benign findings | Findings during `benign.sh` and during a fixed quiet workload |
| Dropped events | The sensor's own drop counter over the run |
| Cost | CPU seconds and peak resident memory of the sensor set over the run |

Results are written as one JSON document per run under `docs/measurements/`, with the kernel, the sensor versions and the pack version.

**Parity for an area** means that, on every supported kernel and for three consecutive runs, the Rust sensor: detects every scenario in the area that the existing sensors detect; has completeness at least equal; produces no benign finding the existing sensors do not; drops no events at the harness's load level; and costs no more CPU. A scenario the Rust sensor detects and the oracle misses is recorded as better and does not count against parity.

**The first library** covers each rule in the first pack with at least one scenario, and each area with at least five.

## Controlled exercises

A controlled exercise checks that detection works on a real goatnet. A platform admin starts a short run of harmless scenarios on named hosts. At the end, a report says for each scenario whether it reached the sensor, the goat event store, the finding, the dashboard and the page. A quiet dashboard then means "nothing happened", not "nothing could be seen". Exercises start only when a person starts one, and nothing else in the window is treated as an exercise. The rules are in [ADR 1338 amendment 1](../adr/1338-endpoint-detection-runs-existing-sensors-behind-goat-contracts-and-a-goat-rust-sensor-replaces-them-on-measured-parity.md#amendment-1-2026-12-15--detection-is-proven-by-controlled-exercises-started-on-demand-only). Status: the manifest, the tag, the window and the verifier's admission of a run are built as a library in `crates/goat-edr/src/exercise.rs`, and the runner's planning step in `crates/goat-edr/src/exercise_plan.rs`; no command calls either yet. The runner's command, the verifier service, the routing, the scenarios and the panel are designed, not built (see the parts table below).

**A run, step by step.**

| Step | Where | What happens |
|---|---|---|
| 1. Start | the starter's workstation | `goat edr exercise run --host <host>... --scenario <id>...` sets the window from the scenarios and each host's osquery pack (see The window, below), drops each scenario a host cannot see, writes the manifest and asks the starter's FIDO2 key to sign it with `ssh-keygen -Y sign -n goat-edr-exercise`. Nothing is written to disk |
| 2. Register | the site's monitoring hosts | The runner sends the signed manifest to the verifier. The verifier refuses it unless the signer is on `goatnet_edr_exercise_starters`, the window has not ended, lasts at most 125 minutes and starts at most five minutes ahead of the verifier's clock, and the run id is new. It records `OperatorActionV1` `edr.exercise.start` with the starter as actor |
| 3. Expect | the verifier | For each host and scenario, the verifier computes the tag and publishes `goat_edr_exercise_expected{run, host, scenario, rule}`, valued at the scenario's expected count for that rule, until the window ends |
| 4. Act | each named host | The runner connects over SSH as the starter and streams the scenario's `run.sh`, with the tag on standard input, never on its command line. The script first reports its provenance back over that connection (below), then does its one harmless act, puts the tag in a field the sensor records, and undoes what it did. The runner passes the provenance to the verifier |
| 5. Route | `goat-edr`, the verifier, the site's Prometheus and Alertmanager | `goat-edr` labels `goat_edr_findings_total` with `tagged`: `true` when it copied a tag-shaped value into the finding. `EdrFindingPage` pages an untagged finding of an `active` rule at high or critical severity on the normal route exactly as outside a run, and no exercise state touches it. A tagged finding is routed one at a time by the verifier, and pages only when an untagged finding of the same rule and severity would: an `active` rule, high or critical. A `detect-only` finding is counted and never pages, tagged or not. The verifier runs at all times on the site's monitoring hosts; for each tagged finding it reads the finding record from OpenObserve, classifies it (What counts as an exercise, below), and, when the finding may page, sends Alertmanager one alert for it, labelled with the finding's id: `EdrExerciseFindingPage` on the exercise route, read only by platform admins, if it is an exercise, and `EdrFindingPage` on the normal route otherwise. The verifier publishes `goat_edr_exercise_routed_through_seconds`, the time up to which it has routed every tagged finding, held back while OpenObserve's `edr:goat` stream for a host is behind. `EdrTaggedFindingUnrouted` pages on the normal route when tagged `active` high or critical findings have risen in the last 15 minutes and that time is more than 10 minutes old or absent from Prometheus: the rule reads a missing series as time zero (`or on() vector(0)`), so a late, stopped or unscraped verifier fails to the normal route. No count of exercise findings is subtracted from any other count |
| 6. Reconcile | the verifier | When the window ends, the verifier writes the report, clears its expected series, deletes the nonce, and records `edr.exercise.end` |

**The tag** is the first 16 bytes of HMAC-SHA-256 over the run id, the host and the scenario, keyed with the run's nonce, written as `goatx-` and 32 hex digits. `goat-edr` copies a value of that form from the event's command line, file path or user name into `exercise_tag` on the finding, without checking it; only the verifier, which holds the nonce, can check it.

**The provenance.** The tag is visible on the host while the act runs, for example in a process list, so it cannot by itself show that a finding came from the act. Before its act, `run.sh` writes to the runner's SSH connection the values that tie a finding to this act, and the runner hands them to the verifier, never through a file on the host:

| Source | Provenance a finding must carry |
|---|---|
| auditd | `auid` and `ses` equal to the runner's login uid and audit session id (`/proc/self/loginuid`, `/proc/self/sessionid`), which pam_loginuid sets at login and a process without `CAP_AUDIT_CONTROL` cannot change |
| Falco | `user.loginuid` equal to the runner's login uid, and the runner's session process among the process's ancestors (`proc.apid`) |
| osquery | a path inside the scenario directory: a new directory `run.sh` creates as root with mode 0700 and reports, so no other user can put a file, a setuid copy or a listener's executable in it |
| Perimeter, deception | the source address and port of the connection `run.sh` made |

A finding whose tag verifies but whose provenance does not match is tag misuse: it is real, pages on the normal route, and is listed first in the report. A process with root on the exercised host can forge provenance; it can equally stop a sensor, which `EdrSensorStopped` pages.

**What counts as an exercise.** The verifier decides for each finding record, never from an aggregate series. A finding is an exercise finding only when all of these hold: its tag equals the tag the verifier computed for its host and scenario; it carries the provenance the runner reported for that host and scenario; its rule is one the scenario's `expect` names; its time is inside the window; and the scenario's expected count for that rule is not yet reached. Every other finding in the window is real: one with no tag, a tag that does not verify, a verifying tag without the act's provenance, a rule the scenario does not name, a count above the expected one, or a time outside the window.

**The report**, one per run, is written to the site's audit store, readable by platform admins, and never committed to a repository:

| Section | Content |
|---|---|
| Run | Run id, starter, window, the manifest's signature check |
| Expected | For each host and scenario: seen or missed at each hop the scenario names, with the time each hop was reached; the page hop is given for each rule the scenario expects, and as not expected for a rule that is `detect-only` or whose severity is below high; or not run, with the sensor or query the host lacks |
| Real | Every finding and every tagged event in the window that did not match, each with the reason it did not match |

A missed hop is a defect against the part that dropped it.

**Scenario additions.** A scenario that may run on a goatnet host adds five fields to `scenario.yaml`. `exercise: true` marks the scenario safe on a live host. `tag_in` says where the tag goes: `cmdline`, `path` or `user`. `hops` lists the hops the report checks: `sensor`, `event`, `finding`, `series`, `page`, or the layer's own counter for perimeter and deception scenarios. `requires` names the sensor and, for osquery, the scheduled query that must see the act: the runner reads each host's sensor entries and measured tier, and does not run the scenario on a host without them. `hold` says whether the act lasts a fixed time, in seconds, or `until_next_run` of the query; only an osquery scenario names a query and holds until its next run. Each rule in `expect` carries the count of findings the act makes: two for an osquery scenario, the added row and the removed one. `run.sh` reads the tag from standard input, reports its provenance, makes no change that outlives the scenario, and finishes within the window.

**The window.** Falco and auditd record an act as it happens, so their scenarios need minutes. osquery runs each query on its interval and reports only rows added or removed since the last run, so an osquery scenario keeps its change until the next run (the added row) and reverts it, which shows at the run after (the removed row). The scenario expects both rows, and the window must cover two intervals of its query on that host's pack, plus five minutes for the hops after the sensor. A removed row that arrived after the window would not verify and would page as real. With the intervals in `ops/ansible/roles/goat-osquery/defaults/main.yml`:

| Query | Full pack | Reduced pack (`no-btf` tier) |
|---|---|---|
| `listening_ports` | 300 s: window 15 min | 900 s: window 35 min |
| `goat_config_files` | 300 s: window 15 min | 900 s: window 35 min |
| `suid_bin` | 3600 s: window 125 min | not in the pack: not run |

The runner refuses a window over 125 minutes, the setuid scenario's need on the full pack. A run that includes the setuid scenario lasts that long for every scenario in it.

**The first exercise set**, one scenario per rule and per sensor:

| Sensor or layer | Scenario | The harmless act |
|---|---|---|
| Falco | Shell in a container | Start `sh -c true` in a throwaway container named with the tag, then remove it |
| Falco | Read of a sensitive file | Open a file the pack marks sensitive for reading, from a process whose command line carries the tag |
| Falco | Unexpected outbound connection | A TCP connect to an address in 192.0.2.0/24 (TEST-NET-1), which reaches nobody, from a process whose command line carries the tag |
| auditd | Write to a watched file | Create and remove a file named with the tag in a directory goat-auditd watches |
| auditd | Privilege change | A process carrying the tag changes its user id with `setpriv` and exits |
| osquery | New listening port | Listen on a high port from a listener whose executable is copied into the scenario directory under a name carrying the tag, until `listening_ports`' next run, then close |
| osquery | Change to goat's configuration | Create the scenario directory under `/etc/goat-edr/`, which no service reads file by file, and in it a file named with the tag, keep it until `goat_config_files`' next run, then delete it. Both packs run this query, so it is the osquery exercise for a `no-btf` host |
| osquery | New setuid binary | Copy `/bin/true` into the scenario directory, created inside a directory `suid_bin` scans, under a name carrying the tag, set its setuid bit until `suid_bin`'s next run, then delete it. Full pack only: the reduced pack has no `suid_bin` query |
| Perimeter | Rejected relay handshake | A connection to the site's relay with a client certificate the relay must reject, its subject carrying the tag |
| Deception | Decoy login | A login to a decoy SSH or Postgres listener with the tag as user name |
| Deception | Bait-file read | A read of a bait file from a process carrying the tag |

**The dashboard.** The Endpoint detection dashboard gets a panel of exercises sent and seen per sensor and per hop, from `goat_edr_exercise_expected` and the report's `goat_edr_exercise_seen{run, sensor, hop}`. Each sensor also shows the time of its last complete exercise.

**The parts:**

| Part | Home | Status |
|---|---|---|
| The manifest, the tag and the search for a tag-shaped value, the window from the scenarios' holds, and the verifier's admission of a run (signature by `ssh-keygen -Y verify` in the `goat-edr-exercise` namespace for the manifest's starter, window at most 125 minutes, not ended and starting at most five minutes ahead, run id new in the verifier's ledger) | `crates/goat-edr/src/exercise.rs` | Built as a library, with tests that sign with a generated key; no command calls it yet |
| The runner's planning step: read `scenario.yaml` and check its exercise fields against each other, drop each scenario a host cannot see (no entry for its sensor in the host's `sensors.d`, or its query missing from the host's osquery schedule), and size the window from the remaining holds, an osquery scenario's from its query's interval on that host | `crates/goat-edr/src/exercise_plan.rs` | Built as a library, with tests; no command calls it yet |
| `goat edr exercise run`: reading each host's sensor entries and osquery schedule over SSH, the SSH runner and the starter's signing step | `crates/goat-edr/` | Designed, not built |
| Verifier service: expected series, per-finding routing of tagged findings, report | `crates/goat-edr/`, on the site's monitoring hosts | Designed, not built |
| The `tagged` label on `goat_edr_findings_total`; `EdrFindingPage` on untagged findings; the verifier's per-finding alerts; `EdrTaggedFindingUnrouted`; the exercise route | `ops/compose/goat-obs/prometheus/rules/endpoint-detection.yml`, the obs-host Alertmanager route | Designed, not built |
| `goatnet_edr_exercise_starters` | the goatnet's configuration | Designed, not built |
| The exercise set | `tests/edr-scenarios/` | Designed, not built |
| Sent-and-seen panel | `gen-dashboards.py` | Designed, not built |

## Replacement, one area at a time

The Rust sensor takes over an area from the existing sensors only after the harness measures parity for it. The order is process execution, file integrity, network, then the rest: host state, the audit area, and enforcement. Status: designed, not built.

For each area the steps are the same:

1. The Rust sensor emits the area's events beside the existing sensors. Rules read the existing sensors' events.
2. The harness measures parity. The result is committed.
3. A reviewed change switches the area's rules to read `sensor.name: goat-sensor`, and the adapters stop rendering that area into the old sensor's configuration. The old sensor keeps running for its other areas.
4. The change climbs the release ladder from the development goatnet. Rolling back is reverting the change: the old sensor is still installed.
5. A sensor is uninstalled when no area reads it.

auditd is retired last. On a host whose baseline requires the audit daemon itself, auditd stays installed with the baseline's rules and stops being a detection source.

## Coexistence with a DoD-provided endpoint tool

On some deployments the network's owner installs its own endpoint tool on the same host. goat's detection is complete without it and is arranged so the two never contend for one kernel interface. Status: designed; the rules are measured on a shared host in stage 8.

| Interface | Rule for goat |
|---|---|
| fanotify permission events | Never used. Falco, the Rust sensor and Tetragon attach eBPF programs; auditd reads the audit socket; osquery reads files |
| Kernel modules | None loaded. Falco runs on the modern eBPF probe only |
| The audit subsystem | goat owns auditd and its rules, in `/etc/audit/rules.d/50-goat.rules`. osquery's process auditing stays off, because it cannot share the audit socket with auditd |
| eBPF tracing | Tracing programs from several owners attach side by side. The cost is CPU per event, so a host class is measured with both stacks running before it enters service |
| Exclusions | Each stack excludes the other's binaries and data directories. The co-resident tool's process names are a deployment-supplied list (`@coresident_processes`) |
| Response | The co-resident tool acts on the host. goat acts on the mesh. Neither stops the other's agent; goat pages when the co-resident tool's process disappears, as it does for its own sensors |
| Telemetry | Separate. goat's events stay on the site |

What goat's detection does that a host-only tool does not: it works in full with the site cut off; it keeps process and file telemetry on the site; it runs unchanged at a partner's site under that partner's control; every rule is readable and changed by review; an event names the SPIFFE identity and mesh peer; the response removes the machine from the mesh; and findings are correlated with decoys and enrollment. Signature-based file scanning is not part of goat's stack.

## Hosts

| Host | Kernel | Notes |
|---|---|---|
| OnLogic Karbon 801 and 802 (x86) | Ubuntu 24.04, FIPS flavor | The stage 1 role turns auditd on |
| TSI V3 blades (x86) | Ubuntu 22.04 or 24.04, FIPS flavor; Secure Boot | Secure Boot refuses unsigned kernel modules, which the eBPF-only design never needs. Containers run under Podman |
| Cloud VMs | Debian 13, x86 and arm64 | Falco and the Rust sensor both build for arm64 |

A phone peer runs no host sensor; it is covered at the mesh by the same isolate and revoke.

### Capability tiers

A host's tier comes from its kernel, measured on the host at every deploy by `ops/ansible/tasks/host-detection-capability.yml`, never from a list of hardware or host names. The task reads whether kernel BTF is readable (`/sys/kernel/btf/vmlinux`) and whether the kernel audits system calls (`CONFIG_AUDITSYSCALL`, from `/proc/config.gz` or `/boot/config-<release>`), and writes `goat_host_btf`, `goat_host_audit` and `goat_host_detection_tier` for node-exporter. A host whose kernel changes, or a Jetson replaced by a Karbon under the same name, moves tier on its next deploy.

| Tier | Kernel | Sensors | Hosts measured on the development goatnet |
|---|---|---|---|
| eBPF | BTF readable, syscall auditing | auditd, osquery, Falco with its modern eBPF probe, and later the Rust sensor | The four Karbons (Ubuntu 24.04, 6.8 generic) and a Debian 13 cloud-kernel VM (6.12): BTF and audit present |
| No BTF | Syscall auditing, no BTF | auditd and osquery. No Falco: its modern probe needs BTF, and its other drivers are a kernel module or a probe compiled per kernel, which this design does not ship | The Jetson AGX Thor (Ubuntu for Tegra, 6.8.12-tegra): `CONFIG_AUDIT=y`, `CONFIG_AUDITSYSCALL=y`, no `CONFIG_DEBUG_INFO_BTF` |

The no-BTF tier is an interim state. It exists for the Jetsons until they are replaced, and gains no work of its own beyond the two sensors above.

Built: the measurement and its metrics, and auditd on both tiers (`goat-auditd` reads the host's own syscall table, so its rules render for aarch64 Tegra as for x86). Built: the Falco role skips a host whose measured tier is not `ebpf`, by the same measurement, never a host or group name, so a Jetson whose kernel gains BTF gets Falco. It prints that it skipped and why, removes `goat-edr`'s Falco file, and writes `goat_falco_skipped{reason="no-btf"} 1` (0 on an `ebpf` host), which names each host that runs no Falco because of its tier. A host where Falco stopped is not in that series; `goat_edr_sensor_unit_active` reports it. osquery on the no-BTF tier is measured to run: osquery 5.24.1's official aarch64 build (checksum verified against the release) ran on the Thor from a temporary path, with no install, and answered `os_version` and `kernel_info`. Built: `goat-osquery` gives a `no-btf` host the reduced pack by the same measurement, and runs no event tables on any host.

## Sequence

The work is ordered so that each stage is useful when it lands and is proven before the next depends on it. Every deploy climbs the release ladder from the development goatnet, and every rule starts `detect-only`.

| Stage | Deliverable | Test or measurement | Unblocks |
|---|---|---|---|
| 0. Contracts | The event schema as a JSON Schema file, the rule format's schema and loader, and the response record, in `crates/goat-edr/`; this document's three contract sections made exact by them | Schema validation tests; a rule loader test that accepts the example rule and refuses a rule with no `tests`, an unknown operator or an unresolved list | Every later stage. Adapters, rules and the harness are written against the contracts |
| 1. Sensors on the development goatnet | Roles for Falco (modern eBPF probe), auditd with Laurel, and osquery standalone; `goat-edr`'s adapters deployed by its role after the sensor roles, then goat-logship's `edr:goat` source turned on there, which carries the sensors' events through `goat-edr`; `runtime:falco` and `host:drift` wait until the sensors' log directories grant a group goat-logship reads by. First step: on one host of each class, confirm BTF is readable and Falco's modern probe starts | A test event from each sensor arrives in OpenObserve with its OCSF class; stopping a sensor's unit fires `EdrSensorStopped`, delivered with the roles; CPU and memory per sensor measured on each host class | Stage 2: real sensor output to write adapters against. Event logging for every Linux host |
| 2. The goat layer | `goat-edr` with the three adapters, the resolver and user-space enrichment, the rule engine, and the first rule pack with recorded-event tests; the correlation rules | Replay tests for every rule; on the development goatnet, a triggered rule produces a finding that carries the SPIFFE ID and peer; a drill that uses a decoy from a host produces one page naming the workload and peer | Stage 3: findings worth responding to. Stage 4: a rule engine for scenarios to exercise |
| 3. Ladder rollout | The response interface: the record, the `goat edr respond` commands, the audit record; rules moved from `detect-only` to `active` one reviewed change at a time; the review runbook. Built ahead of the commands: the [containment runbook](../operations/edr-containment-runbook.md), with each rung on the built commands. The ladder goes up one rung per release-ladder step: page, then isolate and release, then revoke | The stage 2 drill, with the site's WAN link down: the operator isolates the peer from the site alone, the peer loses fabric reach, and `release` restores its groups exactly | Containment a site executes alone. Alert review as an operating duty |
| 4. Scenario library | `tests/edr-scenarios/` with the first library, the live harness, and one disposable VM image per supported kernel | Every scenario detected by the existing sensors on every supported kernel, three runs each; results committed under `docs/measurements/` | Stage 5 and 6: an oracle to compare against. A regression suite for the pack |
| 4a. Controlled exercises | `goat edr exercise run`, the verifier and report, the exercise route, `goatnet_edr_exercise_starters`, the first exercise set and the sent-and-seen panel, under [Controlled exercises](#controlled-exercises) | On the development goatnet: every scenario in the first set seen at every hop it names on each host it can run on, and a finding with a wrong tag in the window paging on the normal route | A quiet dashboard that is shown to be quiet; the same checks on each goatnet the ladder reaches |
| 5. SPIFFE tagging | `crates/goat-edr-sensor/`: the user-space half, the Aya programs for process, network and file, and its adapter, running beside Falco | Harness run with both sensor sets: `identity_source: kernel` on the Rust sensor's events; share of events with an identity compared with the resolver's; drops and cost recorded on each kernel | Stage 6: a Rust sensor that emits real events to measure |
| 6. Replace process execution | The area switched to the Rust sensor by the five steps under [Replacement](#replacement-one-area-at-a-time) | Parity for the `process` area, committed | Falco and auditd no longer carry process execution |
| 7. Replace file integrity, then network, then the rest | One area per change, in that order; a sensor uninstalled when no area reads it; Tetragon enforcement taken up under its own ADR | Parity for each area, committed before its switch | The end state: one Rust codebase and one detection plane |
| 8. Co-residence | On a host that carries a DoD-provided endpoint tool: both stacks installed, exclusions applied | Both stacks healthy under the harness's load; CPU and memory with both recorded for the host class | Deployments on networks whose owner requires its own tool. Runs as soon as stage 1 is done and such a host is available; it does not wait for stages 5 to 7 |
