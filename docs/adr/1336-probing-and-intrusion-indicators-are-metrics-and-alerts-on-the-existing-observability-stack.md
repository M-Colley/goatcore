# ADR 1336 — Probing and intrusion indicators are metrics and alerts on the existing observability stack

| Field | Value |
|---|---|
| Status | Accepted — first slice built: Zenoh ACL unmatched sessions, front-door probe counters, relay handshake rejects, the Perimeter and anomalies dashboard. Other indicators designed, not built ([design](../design/intrusion-and-probing-observability.md#status)). |
| Date | 2026-12-12 |
| Repo scope | goat core |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1022](1022-zenoh-denial-observability.md), [ADR 1055](1055-relay-observability-logging-stats-anomaly-processor.md), [ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md), [ADR 1312](1312-one-threat-model-with-a-row-for-every-component-and-hop-and-ci-refuses-one-without.md), [ADR 1333](1333-threat-indicators-travel-between-goatnets-as-a-released-fabric-topic-and-a-receiving-goatnet-treats-them-as-advice.md) |

## TL;DR (for a layperson)

A goatnet's operators should see who is trying to get in from the internet and what inside the goatnet is doing something nobody set up. Most of the evidence is already written down somewhere: in the web front door's request log, in the relays' logs, in the data router's log. Nobody counts it, so nobody is told. This decision counts that evidence with the monitoring every goatnet already runs, turns each count into an alert that reaches the on-call people the usual way, puts all of them on one dashboard, and sends a weekly summary. Nothing new is installed, and nothing blocks anyone automatically: people decide what to do.

## Context

Each goatnet runs Prometheus, Alertmanager and Grafana (the obs-host role, or the co-located goat-obs stack), node-exporter with a textfile directory, and goat-logship, a Vector collector that already reads the Traefik access log, journald and several container logs. Alerts route by severity: critical to PagerDuty and ntfy, warning to Slack, email and ntfy.

The signals of probing and intrusion exist in those sources and are not counted. Traefik logs every request to the internet-facing `enrollment` entrypoint and no rule reads 401, 403 or scanner paths. goat-relay logs every rejected handshake and the on-relay publisher counts only one reason of nine. The Zenoh router writes "did not match any configured ACL subject" when a session matches no ACL rule, then drops every message on that session silently; nothing counts the line, so a connected router can move no data for weeks while every health check stays green. The deception layer ([ADR 1247](1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md)) is the one detector that pages today.

A detection system can also be built as its own product: a SIEM, an IDS on a span port, or a host agent fleet. Each adds a service per goatnet that must be run, patched, secured and itself monitored.

## Decision

1. **An indicator is a metric, an alert rule and a dashboard panel on the existing stack.** Each is collected by one of three existing paths: a goat-logship `log_to_metric` transform exported on the collector's metrics port, a node-exporter textfile written by an existing probe or a small script on the textfile directory, or a Prometheus scrape job. No indicator adds a service, a store or a listening port reachable from outside the host.
2. **Two layers.** External indicators count attempts from outside against the front door, public and management DNS, the relays, exposed SSH and SSM, and the cloud edge. Internal indicators count events inside the goatnet that no declaration explains: unmatched ACL sessions, unexpected peers and sign-ins, decoy touches, attestation failures, undeclared listeners, egress from hosts that should send none. The list, with each indicator's source, metric, threshold and status, is [docs/design/intrusion-and-probing-observability.md](../design/intrusion-and-probing-observability.md).
3. **Routing uses the existing severity tiers.** Probing from outside is `warning`. An indicator is `critical` only when it means an intruder is inside (a decoy touched, a membership revert) or the fabric has stopped moving data (an unmatched-session storm). Every rule carries `category: perimeter` or `category: anomaly`; no route is added for it.
4. **Thresholds key on what a goatnet's own monitoring never sends.** Blackbox and health probes produce steady 401 and 404 answers; rules count scanner paths, 401 and 403 on the public entrypoint, mesh-allowlist 403s, and handshake rejects a valid client cannot produce. Each rule's promtool test includes the self-traffic case that must not fire.
5. **Labels are bounded.** No metric label carries a request path, user name, token or unbounded address. A source address appears only on a top-N gauge whose N is fixed in code.
6. **One Perimeter and anomalies dashboard per goatnet and one weekly report.** The dashboard is generated with the rest of the suite. The weekly report is a script on the obs host that queries the local Prometheus and mails the goatnet's existing digest recipients.
7. **Indicators advise; they do not act.** No indicator blocks an address, changes an access rule or removes a peer. Sharing an indicator with another goatnet follows [ADR 1333](1333-threat-indicators-travel-between-goatnets-as-a-released-fabric-topic-and-a-receiving-goatnet-treats-them-as-advice.md).

Build state: the first slice is built. It is the Zenoh ACL unmatched-session counter, front-door probe counters from the Traefik access log, relay handshake-reject counters by reason, and the dashboard. Each later indicator records its state in the design document when built.

## Alternatives considered

The chosen option wins because every goatnet already runs, secures and monitors the stack it uses, so each indicator costs a transform or a script and a rule file.

**A SIEM per goatnet or a shared one (OpenSearch Security Analytics, Wazuh, Elastic).** Correlation rules and a case workflow come built in. Each goatnet would run a second search and alerting stack beside Prometheus and OpenObserve, and a shared one would tie every goatnet's detection to one party's availability, which a goatnet that must run when cut off cannot accept. A goatnet that wants one can still read goat-logship's OCSF stream into it.

**A network IDS (Suricata or Zeek) on each internet-facing host.** It sees TLS failures and scans below the application. On the relays and front door most traffic is TLS that the IDS cannot read, so it would add little to the application logs for the cost of packet capture on every relay. It stays an option for E4 if HAProxy's logs prove insufficient.

**Automatic blocking (fail2ban or CrowdSec).** It stops a scanner quickly. The front door's sources are bridge addresses until PROXY protocol is enabled, so a ban would block every client at once; and an automatic block is a way for an attacker who can forge a source to deny service to a real one. Rejected for now; decision 7 keeps a person in the loop.

## Consequences

**Positive.** Probing and silent internal failure become alerts on day one of a goatnet, through the paging the goatnet already has. A connected router that is being denied at the ACL becomes visible within minutes. No new service needs a FIPS build, a pin, a role or a threat-model row of its own.

**Negative.** Log-derived counters are only as complete as the log: Traefik does not log TLS failures at INFO, goat-relay does not log admission-cap refusals, and the front door sees no real client address until PROXY protocol is enabled. Those gaps are rows in the design document with status designed, not built. Counters held in Vector reset when the collector restarts, which Prometheus `increase()` tolerates. Each threshold is a number set from one goatnet's baseline and is revisited when a goatnet's alerts show it is wrong.

## Assessor view (SCA-R)

The decision implements continuous monitoring (CA-7), system monitoring for attacks and indicators of attack (SI-4, SI-4(4), SI-4(5)), audit review and reporting (AU-6, AU-6(1)) and incident handling input (IR-4) on components that are already in the authorization boundary. It adds no new component, so no new boundary, interconnection or data store. Residual risk: indicators are threshold-based and can miss a slow probe below threshold; the weekly report's week-over-week comparison is the compensating control. No waiver is needed.

## Trigger conditions for revisit

- A goatnet's warning-tier volume from `category: perimeter` exceeds what its on-call reviews, measured by the weekly report.
- An indicator needs correlation across goatnets or over months that Prometheus retention cannot hold.
- PROXY protocol is enabled on the front door, which makes source-based rate limits possible.
- goat-relay gains a Prometheus endpoint of its own, which replaces the log-derived relay counters.
