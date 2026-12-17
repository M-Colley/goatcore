# ADR 1338 — Endpoint detection runs existing sensors behind goat contracts, and a goat Rust sensor replaces them on measured parity

| Field | Value |
|---|---|
| Status | Proposed. Built: goat-logship's default-off `runtime:falco` and `host:drift` sources and its auditd source. Designed, not built: everything else here; [endpoint-detection.md](../design/endpoint-detection.md) carries the status of each part |
| Date | 2026-12-12 |
| Repo scope | goat core: `docs/design/endpoint-detection.md`; designed homes `crates/goat-edr/`, `crates/goat-edr-sensor/`, `ops/edr/`, `tests/edr-scenarios/`, and Ansible roles for Falco, auditd with Laurel, and osquery |
| Amends | [ADR 0800](0800-open-source-edr.md) (osquery runs standalone, without Fleet; a goat layer and three contracts sit above the three sensors; the response ends at the mesh; the three sensors are the starting point and the comparison baseline for a goat Rust sensor, and are retired area by area on measured parity) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 0106](0106-sovereign-tooling-preference.md), [ADR 0206](0206-island-mode-by-construction.md), [ADR 0811](0811-audit-log-integrity.md), [ADR 0815](0815-observability-stack.md), [ADR 1031](1031-credential-revocation-mesh-first-offboarding.md), [ADR 1088](1088-membership-transfer-engine.md), [ADR 1091](1091-quarantine-isolation-lane.md), [ADR 1098](1098-platform-workload-decomposition.md), [ADR 1109](1109-fleet-management-dimension-and-pull-convergence.md), [ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md), [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), [ADR 1331](1331-logs-reach-the-monitoring-hosts-over-the-site-lan-vector-to-vector-with-mutual-tls-on-spiffe-certificates.md) |

## TL;DR (for a layperson)

Every goat host needs something watching for an intruder: a program started where none should run, a secret file read by the wrong process, a connection to somewhere unexpected. goat starts with three established open-source watchers and adds its own thin layer that says which goat service an event belongs to, applies goat's own rules, and can cut a suspect machine off the private network in a way that is easy to undo. Over time goat writes its own single watcher in Rust and swaps it in one area at a time, and only where tests against a library of rehearsed attacks show it detects at least as much as the tools it replaces. Had goat bought a commercial product, detection would stop working at a site that is cut off, and the records of what runs on each machine would leave the site.

## Context

[ADR 0800](0800-open-source-edr.md) chose Falco, osquery with Fleet, and auditd. The receiving side of that decision exists: goat-logship carries sources for all three and maps them to OCSF classes, and events travel to OpenObserve on the site's monitoring hosts ([ADR 1331](1331-logs-reach-the-monitoring-hosts-over-the-site-lan-vector-to-vector-with-mutual-tls-on-spiffe-certificates.md)), with Prometheus and Alertmanager for counters and pages ([ADR 0815](0815-observability-stack.md)). The sensor daemons and their Ansible roles are not built.

Three sensors with their stock rules leave three gaps. The rules know nothing of goat's own surfaces: a SPIRE agent socket, a mesh private key, a data-router container, a planted decoy. An event names a process and a container, so a person has to map it back to a goat workload and mesh peer by hand. Detection ends at a page; nothing removes the machine from the mesh.

goat also wants one small, auditable sensor in Rust that knows a workload's SPIFFE ID at the moment an event happens in the kernel. A kernel sensor is the expensive part to build and keep working across kernels, so it cannot be the first step, and it cannot replace a tested sensor on the strength of its design alone.

The supported hosts are the OnLogic Karbon 801 and 802, the TSI V3 blades, and cloud VMs, all on kernels that expose BTF. The Jetson family is being retired and nothing here depends on it. On some deployments a DoD-provided endpoint tool is installed beside goat by the network's owner.

## Decision

1. **Three existing sensors run now, feeding the pipeline goat already has.** Falco on its modern eBPF probe, with no kernel module; auditd with Laurel; and osquery standalone, with no Fleet server. Their output reaches goat-logship, then OpenObserve, Prometheus and Alertmanager on the site's monitoring hosts. No second pipeline, store or console is added.

2. **A thin goat-owned layer sits on top.** It has four parts:
   - a goat rule pack for goat's own surfaces;
   - an enrichment step that puts the workload's SPIFFE ID and the host's mesh peer on every event;
   - correlation of host findings with decoy hits ([ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md)) and enrollment events;
   - a response ladder with three rungs: page, then reversible mesh isolation, then the existing revoke. Isolation is the `QUARANTINED` group of [ADR 1091](1091-quarantine-isolation-lane.md), entered and left on an operator's command as that ADR decides. Revoke is [ADR 1031](1031-credential-revocation-mesh-first-offboarding.md), unchanged. The site's own management plane executes every rung, so the ladder works with the site cut off ([ADR 0206](0206-island-mode-by-construction.md)).

3. **Tetragon follows later** for in-kernel enforcement on named services, once detection is running and tuned. Enforcement is recorded in its own ADR when it is taken up.

4. **Three contracts separate the sensors from the goat layer from the first day.**
   - **A goat event schema.** Every sensor's output is translated into it by one adapter per sensor. Nothing above an adapter reads a sensor's native format.
   - **A goat rule format.** Detection logic is written in it and run by the goat layer. Falco's rule language carries no goat detection logic; the Falco adapter renders the Falco configuration that makes Falco emit the events the rule pack needs.
   - **A response interface.** The ladder's rungs are requested through it, and nothing else moves a peer in response to a finding.

   Falco, auditd and osquery each sit behind an adapter. The first version of each contract is in [endpoint-detection.md](../design/endpoint-detection.md).

5. **The first clean-room Rust piece is in-kernel SPIFFE tagging, added beside the existing sensors.** A Rust user-space component writes mappings from cgroup ID to SPIFFE ID, taken from SPIRE's workload attestation, into a BPF map. An eBPF program written with Aya reads the map and stamps the SPIFFE ID on the process, network and file events it emits. It runs alongside Falco and feeds the same event schema through its own adapter. It replaces nothing when it is added.

6. **Detections are compared by differential testing.** A library of replayable attack scenarios runs against both sensor sets on the same host, and the findings are compared scenario by scenario. The existing sensors are the oracle: the Rust sensor is judged against what they detect.

7. **The Rust sensor replaces the existing sensors one area at a time.** The order is process execution, file integrity, network, then the rest. An area moves only when the scenario library measures the Rust sensor at parity or better for that area on every supported kernel. The end state is one Rust codebase and one detection plane, with Falco, auditd and osquery retired. No sensor is retired on an argument; each retirement cites its measurement.

8. **goat's detection stands alone and coexists with a DoD-provided endpoint tool.** goat uses no fanotify permission events and loads no kernel module. goat owns auditd and its rule files; osquery's own process auditing stays off. goat's response acts on the mesh, and the co-resident tool's response acts on the host. goat's detection is complete without the co-resident tool and is built to exceed the baseline that tool provides: it works with the site cut off, keeps telemetry on the site, names the workload, and removes a machine from the mesh.

9. **Nothing about a deployment is in the rule pack or the sensors.** Rules name roles; paths, service names, decoy locations and the co-resident tool's process names come from the deployment's configuration. Rule packs and osquery schedules reach hosts as signed, pulled intent ([ADR 1109](1109-fleet-management-dimension-and-pull-convergence.md)).

## Alternatives considered

- **A. One open-source product as shipped.** No single open-source product covers behavior, host state and the audit record. The products that attempt all three bring their own agent protocol, store and console to every site, which duplicates goat-logship, OpenObserve and Alertmanager and puts sensor events on a hop outside [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md). A single sensor as shipped leaves the three gaps in Context. Rejected.
- **D. A clean-room Rust sensor now, in place of the existing sensors.** The license position is clean and the result would be one small binary. A kernel sensor needs testing on every kernel the fleet and every partner run, loses or reorders events under load until it is tuned, and would start years behind the detection coverage of the established projects. Deploying it first would put a young sensor in the kernel path of every host with nothing to compare it against. Rejected as the first step; decisions 5 to 7 reach the same end state with a measurement at each step.
- **E. Procure a commercial product.** Commercial agents detect well. The leading ones are managed from a vendor's cloud, so a cut-off site loses its console and managed detection; they upload process and file telemetry to the vendor; they are licensed per seat, so a partner's site needs its own contract; their agents are closed; and none knows a SPIFFE ID or the mesh. Each of those fails a goat principle ([ADR 0206](0206-island-mode-by-construction.md), [ADR 1208](1208-sovereign-environments-release-namespaces-and-grant-encryption.md), [ADR 0106](0106-sovereign-tooling-preference.md)), and the purchase needs spend goat has not been allocated. Rejected as goat's detection; a commercial agent remains acceptable as a co-resident where a network's owner requires it.
- **Existing sensors with stock rules and no goat layer.** This is decision 1 alone. It is the first stage of the sequence and leaves the three gaps in Context if work stops there. Rejected as the end of the work.
- **Existing sensors plus the goat layer, with no contracts.** The goat layer would read Falco's JSON and carry its rules in Falco's rule language. Every later replacement would then rewrite the rules and the layer together, and two sensor sets could not be compared event for event. Rejected.

## Consequences

**Positive.** Coverage starts with sensors that are already tested across kernels. goat's rules, enrichment, correlation and response are written once against the contracts and survive every sensor change. Each replacement is a measured, reversible step, and the scenario library that gates it is also the regression suite for the rule pack. An event names a workload by SPIFFE ID, so a finding can be joined to fabric audit events for the same identity.

**Negative.** Until the end state, a host runs three daemons plus the goat layer, and during the comparison period it runs the Rust sensor as well; the CPU and memory cost of each is measured before a host class enters service. Falco becomes an event source configured by its adapter, so goat does not use Falco's stock rule set and owns its whole rule pack. Rule tuning is a standing duty. The Rust sensor obliges goat to test on every supported kernel for as long as it ships. An eBPF program that calls a GPL-only kernel helper must carry a GPL-compatible license, so the kernel half of the Rust sensor is dual-licensed while its user-space half stays Apache-2.0. Clean-room means no code is copied from another sensor.

## Assessor view (SCA-R)

Decisions 1 and 2 serve SI-4 (system monitoring) on every Linux host and SI-3 through non-signature-based detection of malicious behavior; signature-based file scanning is not part of goat's stack and is what a co-resident tool adds where one is installed. auditd, owned by goat with its rules under configuration control, produces the events AU-2 selects, and the audit copy lands in the tamper-evident store of [ADR 0811](0811-audit-log-integrity.md). Alert routing through Alertmanager, correlation into one page per incident, and the review runbook serve AU-6. The event stream, the per-sensor absence alarm and the scenario library's recurring results are the evidence CA-7 asks for: the monitoring is shown to detect, on a schedule, by test. The response ladder supports IR-4 with a containment step a site executes alone. The decision continues ADR 0800's open-source position and is consistent with a cATO pathway. Residual risk: a syscall-based sensor does not see work done through io_uring, and a rule can be mistuned; the compensating controls are the independent audit record, osquery's state checks, decoys, and the detect-only period every rule passes before it pages.

## Trigger conditions for revisit

- A supported host class ships a kernel without BTF, or under a lockdown mode that refuses the modern eBPF probe.
- The scenario library measures the Rust sensor below parity for an area on two consecutive releases: that area's replacement is re-planned or dropped.
- Falco, auditd, Laurel or osquery changes license or governance, or drops a supported kernel or architecture.
- A network's owner requires its endpoint tool to be the only kernel tracer on a host.
- A host baseline requires the audit daemon itself after the Rust sensor reaches parity for the audit area: auditd then stays installed with the baseline's rules and stops being a detection source, and decision 7's end state is restated.
- Automatic isolation on a finding is wanted: that changes [ADR 1091](1091-quarantine-isolation-lane.md), which keeps quarantine operator-driven, and needs its own ADR.
- Two sensor sets together exceed the CPU or memory budget measured for a host class.

## Amendment 1 (2026-12-15) — detection is proven by controlled exercises, started on demand only

A detection system that never fires cannot tell a quiet network from a broken sensor: every negative could be a true negative or a false one. goat therefore proves its detection with controlled exercises. A platform admin starts a short, harmless run of named scenarios against named hosts, and a report shows, for each sensor and each hop to the dashboard and the page, which exercises arrived and which were missed. An exercise runs only when a person starts it. Nothing schedules one, so a real attack has no predictable exercise to hide in.

**10. Controlled exercises** follow these rules:

1. **On demand only.** No timer, cron job, CI job or published schedule starts an exercise on a goatnet host. A person listed in `goatnet_edr_exercise_starters` starts each run with one command, `goat edr exercise run`. The list holds the goatnet's platform admins with their FIDO2 SSH keys, and lives in the goatnet's configuration, not in a database. The start and the end of each run are each recorded as an `OperatorActionV1` ([operator-action-audit.md](../design/operator-action-audit.md)) with that person as the actor.
2. **A fresh signed manifest per run.** The manifest names the run id, a random 256-bit nonce, the hosts, the scenarios, and the start and end of the window. The starter signs it with their own key (`ssh-keygen -Y sign -n goat-edr-exercise`). The verifier on the site's monitoring hosts accepts a manifest only when it is signed by a key on the starters list, its window has not ended, and its run id is new.
3. **Exercise events carry a tag bound to the run.** Each scenario on each host carries a tag computed from the nonce, the run id, the host and the scenario. The nonce never reaches an exercised host, and a tag proves nothing for any other host, scenario or run. A tag is visible on the host while the act runs, so a tag alone never makes an event an exercise: the event must also carry the provenance of the act the runner started (rule 4).
4. **Anything that does not match is real.** An event or finding counts as an exercise only when its tag verifies, it carries the provenance the runner reported for that act (the login and audit session of the runner's SSH connection, or a file or connection only that act made), and its host, scenario, expected rule and time all match the manifest. The site verifier makes that decision for each finding that carries a tag, from the finding's own record, and routes that finding alone; a finding without a tag pages as it would outside a run and never passes through the verifier. Everything else in the window is handled as a real finding: it pages on the normal route when its rule is `active` and its severity high or critical, as outside a run, and a `detect-only` finding is counted and never pages. That includes an event with no tag or a wrong tag, a verifying tag without the act's provenance, an unexpected rule, more events than the scenario expects, and an event outside the window. When the verifier is late or down, `EdrTaggedFindingUnrouted` pages on the normal route in its place. No count of exercise findings is subtracted from a count of findings.
5. **Nothing on a host announces a run.** The manifest and the nonce exist only in the starter's session and, for the window, in the verifier. They are never in a repository, a file on an exercised host, a package or a public channel. The runner reaches each host over SSH as the starter and streams the scenario's script over that connection; it leaves no file behind.
6. **Narrow.** A run covers only its named hosts and scenarios, for a window no longer than those scenarios need to be seen, and never more than 125 minutes, the need of the longest scenario in the library. A scheduled osquery query sees a change only at its next run, so an osquery scenario sets the window's length. A verified exercise finding of an `active` rule at high or critical severity pages on a separate exercise route whose receiver only platform admins read; one of a `detect-only` rule is counted and never pages. No other alert is suppressed, delayed or rerouted.
7. **Reconciled.** When the window ends, the report lists each expected exercise as seen, missed, or not run at each hop: the sensor's event, the goat event in OpenObserve, the finding, the Prometheus series that feeds the dashboard panel, and the page on the exercise route. The page hop is reported for each rule the scenario expects, and as not expected for a rule that is `detect-only` or whose severity is below high. A scenario is not run on a host whose sensors or osquery pack cannot see it, and the report names the missing sensor or query, so a host's blind spot is listed and never reported as quiet. It also lists every non-matching event and finding in the window as real. A missed exercise is a defect and is fixed like one. The report is written to the site's audit store and is never committed to a repository.

The scenarios are the library of decision 6 (`tests/edr-scenarios/`): one harmless scenario per detection rule and per sensor, plus the perimeter and deception layers. The runner, the manifest, the verifier and the report are part of `goat-edr`. The Endpoint detection dashboard shows exercises sent and seen per sensor and per hop. Decision 6's differential runs on disposable hosts are unchanged. Exercises run the same scenarios on goatnet hosts under the rules above. [endpoint-detection.md](../design/endpoint-detection.md#controlled-exercises) holds the design and the status of each part.

Status: designed, not built.

Added trigger for revisit:

- An exercise is wanted on a timer or a schedule. That reverses rule 1 and needs a new ADR.

## Amendment 2 (2026-12-16) — stage 1's goat rules are Falco rules in goat-falco's pack

Decision 4 says: "Falco's rule language carries no goat detection logic; the Falco adapter renders the Falco configuration that makes Falco emit the events the rule pack needs." The goat rule format, the rule engine and the adapter's rendering are designed, not built, and hosts need detection before they are. This amendment suspends that sentence for stage 1: until the goat rule format is built, goat's rules are written in Falco's own rule language, in the pack the `goat-falco` role installs. The six rules in that pack are written that way today.

**11. Stage 1's goat rules** follow these rules:

1. **Falco loads goat's pack only.** This reverses #3713, which loaded Falco's own rules (25) and the SigmaHQ Linux rules that map to Falco (122) on every Falco host beside goat's pack. Both sets stay in the repository, pinned and licensed, as source material, and are loaded on no host. A rule from them enters goat's pack only rewritten to the rules below, with its source and licence named.
2. **One catalogue, grown on purpose.** The pack grows from six rules to a catalogue in five areas: inside a container, changes to the host, access, evidence tampering, and network and execution. Each rule's tags name the NIST SP 800-53 controls it gives evidence for.
3. **Detect-only.** Every rule is tagged `detect-only`: Falco records the event, and nothing pages or acts on it until a reviewed change moves the rule.
4. **No command line in alert output.** No rule's output names `proc.cmdline`, `proc.args`, `proc.pcmdline` or `proc.exeline`. The role's render test and its unit test refuse a rule or an output field that does. `goat-edr`'s Falco adapter reads `proc.args` into `process.args` when an event carries it, so `process.args` is empty for Falco events; nothing replaces it.
5. **Every rule that matches writes.** Falco runs with `rule_matching: all`, so an event that matches several rules writes each of them. Rule order is not load-bearing: a specific rule is not hidden by a general one before it.
6. **Deployment specifics come from role variables** (decision 9). A path, program or listener that differs between goatnets is a role variable, set by the goatnet's configuration, not a literal in a rule. The pack reaches hosts through the `goat-falco` role until rule packs are delivered as signed, pulled intent.
7. **Each rule is ported.** When the goat rule format (contract 2) and the rule engine are built, each stage-1 rule is rewritten in that format with a recorded-event test that it matches, and the Falco rule is removed. Falco then returns to an event source configured by its adapter, and the suspended sentence of decision 4 applies again.

**12. Detect-only ends on a date.** Each host exports its Falco rules mode and a review-by date as metrics. The date is set 90 days after the catalogue reaches a goatnet's production hosts. An alert fires on any host still detect-only past its date, until a reviewed change moves its rules out of detect-only or sets a new date with its reason.

**13. A finding names its container's workload.** A root timer on each host records one JSON line per running container: its ID, name, image and image digest. `goat-edr` reads that record as an input and joins each event that carries a container ID to it, so a finding names the workload and the image. It is a stage-1 bridge to decision 5's SPIFFE tagging, which names the workload by identity.

[endpoint-detection.md](../design/endpoint-detection.md) holds the status of each part. Status: Proposed. Built: the six rules in Falco's language, each `detect-only` (rule 11.3); `rule_matching: all` (rule 11.5); Falco loading goat's pack only (rule 11.1) and no command line in alert output with its tests (rule 11.4), both by #3744. Designed, not built: NIST tags on the six rules (rule 11.2); role variables for the six rules' literal paths and program lists (rule 11.6); the catalogue's remaining rules; the review-by metrics and alert (12); the container record and `goat-edr`'s join (13).

Added triggers for revisit:

- The goat rule format and rule engine are built: the stage-1 Falco rules are ported (rule 11.7) and this amendment's rule 11 lapses.
- A rule needs `rule_matching: first` to behave as written. That reverses rule 11.5 and needs a reviewed change to this amendment.
