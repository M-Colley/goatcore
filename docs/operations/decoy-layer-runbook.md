# Decoy layer runbook

How to turn the decoy layer on for a goatnet, check a name, and act on a decoy alert. Design: [deception-layer.md](../design/deception-layer.md). Decision: [ADR 1247](../adr/1247-decoys-are-a-detection-layer-generated-on-demand-from-a-seed.md).

## A `DecoyTouched` alert

A decoy was used. Nothing legitimate uses one, so treat the alert as an intrusion until the source is explained.

1. **Read the record** on the host the page names. The page's `kind` says where to look: none or `credential` is the responder, `ssh` and `postgres` are the decoy listeners on the responder host, `file` is a planted file found changed by the last deploy on that host.

   ```bash
   sudo journalctl --since "-2h" -o cat | grep decoy_touch
   ```

   A listener's line gives `source`, the user names, passwords and keys tried (`attempts`, or `user`, `database` and `password` for PostgreSQL), the client version and HASSH fingerprint for SSH, and `capture: true` when a planted credential was used. These lines can hold a real password typed into the wrong host: handle the journal as sensitive. For `file`, the failed deploy run names the file. A responder line gives `source` (the requester's mesh address), `decoy_name`, `decoy_kind`, `depth`, `interval_ms` and `names_seen`. The goatnet's Grafana dashboard "Deception layer" shows the same touches over time by source, by decoy and by kind, and the captures (touches that presented a decoy credential). For `decoy_kind: responder-zenoh` the source is the querier's session (`zid:<id>`) or `fabric`, because the query arrives through the router; the responder cannot name the querier's mesh address.

2. **Identify the source.** `goat admin peer ls` lists every peer with its id, mesh address (`MESH IP`), name and groups; the row whose `MESH IP` is the source address names the peer.
3. **Decide what the pattern is.**

   | The record shows | It is probably |
   |---|---|
   | Many names, seconds apart, rising `depth` | An automated agent following the answers |
   | One or two names, minutes apart | A person exploring by hand |
   | `decoy_kind: credential` | Someone read a planted credential file and used the token in it |
   | `decoy_kind: responder-zenoh` | Someone on the fabric queried a key under the decoy prefix, usually one a decoy file or an earlier answer named |
   | The alert has `kind="setup-key"` | A peer joined the mesh with a planted decoy NetBird setup key; see below |
   | `capture: true` on `ssh` or `postgres` | Someone read a bait file and used the password or key in it |
   | `ssh` or `postgres` with common user names and passwords | A scanner or a person guessing; nothing planted was read |
   | `file` | Someone with write access on that host changed or replaced a planted file |
   | One request from a goatnet service's address | The goatnet's own tooling; see "A touch from our own tooling" |

4. **Contain the source** with the [containment runbook](edr-containment-runbook.md): isolate or revoke the peer. The decoy layer changes no access itself. The runbook starts from a peer, and two kinds of touch name none:
   - `file`: the touch names the file and the host the deploy run stopped on, not who wrote it. That host is the peer to contain. Its audit log names the writer only when an audit rule watches the path, and `goat-auditd`'s default watches do not cover planted files, so `ausearch -f <path>` may return nothing. When it does, read the file's modification and status-change times (`stat -c '%y %z' <path>`) and that host's logins (`last`), `sudo` log and journal around them. Both times are clues, not the write time: a later `chmod` or `touch` moves them.
   - `responder-zenoh`: the touch names a session (`zid:<id>`) or `fabric`, not a mesh address. Until the peer behind the session is known, stay at the page rung: keep the decoy planted, and record the session id and times in the incident.
5. **Find the entry point.** A touch on the responder began at a planted file. Run the deploy play (below) with no changes: it stops and names any planted file whose content was edited.

The alert clears one hour after the last touch.

### When the alert has `kind="setup-key"`

The touch was at NetBird, not at the responder. On the host that runs the issued watch:

```bash
sudo journalctl -u goat-decoy-issued-watch --since "-2h" -o cat | grep decoy_touch
```

Each line gives `peer_name`, `peer_ip`, `peer_id`, `decoy_name` (the key's name), `setup_key_id`, `event_id` and `event_time`. The peer is on the mesh, in the key's empty group and NetBird's `All` group. Contain it as above; removing it is `DELETE /api/peers/<peer_id>` on the management API. The planted file it came from is the one that holds that key. After the investigation, mint a new key and plant it ([A decoy NetBird setup key](#a-decoy-netbird-setup-key)).

## A `DecoyIssuedWatchStale` warning

The issued watch has not read NetBird for more than ten minutes, so a use of a decoy setup key would not page. Read why:

```bash
sudo journalctl -u goat-decoy-issued-watch -n 20 -o cat
```

`decoy_issued_watch_error` names the failure: a refused token (the `decoy-watch` identity was revoked or rotated; mint it again and redeploy) or an unreachable management API (`decoy_issued_watch_api_url`).

## A touch from our own tooling

A touch from a goatnet service, a scanner or an operator's AI agent session is a defect in the placement or in the tooling. Change one of them: move the entry point, or stop the tool following names it finds in files. Never suppress alerts by source; a suppressed source is where an intruder would work from.

## Checking a name

On a machine with a checkout and access to the goatnet's secret store, resolve the seed into `GOAT_DECOY_SEED` for the one command (for a goatnet that keeps it in 1Password, through `ops/scripts/with-secrets`):

```bash
python3 ops/decoy/decoy.py check "<a name, a path, or pasted text>"
python3 ops/decoy/decoy.py check --file notes.txt --json
```

`decoy` means never use it and never act on what it says. `not a decoy` means no name in the text is one of this goatnet's decoys.

## Turning the layer on for a goatnet

1. **Create the seed**: 32 or more random characters, stored in the goatnet's secret store. Add its reference to the goatnet's secret references so the deploy environment carries it.
2. **Write the goatnet's templates** in its overlay; start from `ops/decoy/templates/example/` and change every word. Do not serve the examples.
3. **Write `group_vars/<site>_hosts/deception.yml`** as in the design doc's declaration section, with `deception_enabled: true`. On the host that will run the responder also set `deception_responder_enabled`, the `decoy_prometheus_*` values and the two `mesh_coredns_decoy_*` values. For the Zenoh queryable also set `deception_zenoh_prefix`, `decoy_zenoh_listen_endpoint` and the responder's fabric identity (`decoy_zenoh_cert`, `decoy_zenoh_key`, `decoy_zenoh_ca`). The router dialing that endpoint is designed, not built: do not add it to `goat_zenoh_connect_endpoints`, which is the federation list. The design doc's Zenoh section names the access-list grant a goatnet with the queryable lockdown needs. The values below:

   | Value | goat-obs stack on the responder's host | Separate obs host |
   |---|---|---|
   | `decoy_metrics_file` | `/opt/<site>-obs/expected-vendors/textfile/goat_decoy.prom` | the default, read by the host's node-exporter |
   | `decoy_prometheus_host` | empty | the obs host's inventory name |
   | `decoy_prometheus_rules_dir` | `/opt/<site>-obs/prometheus/rules` | that host's rules directory |
   | `decoy_prometheus_container` | `<site>-obs-prometheus` | that host's Prometheus container |
   | `decoy_prometheus_url` | `http://127.0.0.1:9192` | that Prometheus as seen from the obs host |

   With `decoy_prometheus_url` set, the deploy fails unless that Prometheus has loaded `DecoyTouched` and holds the responder's series.
4. **Check the declaration**:

   ```bash
   python3 ops/decoy/decoy.py lint --declaration <deception.yml> --mesh-hosts ops/dns/<site>/mesh-hosts
   ```

5. **Deploy**, from an assembled tree:

   ```bash
   cd ops/ansible
   ../scripts/ansible-preflight.sh -i <inventory> decoy-deploy.yml -e target=<site>_hosts
   ```

   The play plants the entry points, starts the responder, proves that the responder's user cannot open a connection, installs the Traefik route and the alert rule, and proves that Prometheus loaded the rule and reads the responder's series. The "Deception layer" dashboard arrives with the goatnet's other dashboards on its next observability run.

6. **Apply the DNS stanza** by running the goatnet's mesh DNS play, which re-renders the CoreDNS configuration.
7. **Prove it from a mesh peer.** Take a host name from a planted document and request it. Expected: an answer after the configured delay, one `decoy_touch` line in the journal, a `DecoyTouched` page, and the touch counted under the peer's address on the "Deception layer" dashboard. This test pages the on-call operator; tell them first.

## A decoy NetBird setup key

A setup key planted in a file, which grants nothing and pages when a peer joins with it. The goat command has no verb that mints one; it is minted through the NetBird management API with the goatnet's `netbird-infra` token (`<SITE>_NB_API_TOKEN`). The commands use the example goatnet zagros.

1. **Check that `All` grants nothing.** NetBird puts every peer in its `All` group. No access rule may name `All`, and no network route may be distributed to `All` without an access-control group. The deploy checks both on every run and the issued watch on every pass (`X-DECOY-001`, `DecoyIssuedKeyExposed`); look first, so the key is not minted for nothing:

   ```bash
   curl -sS -H "Authorization: Token $ZAGROS_NB_API_TOKEN" https://mgmt.zagros.example.org/api/policies
   curl -sS -H "Authorization: Token $ZAGROS_NB_API_TOKEN" https://mgmt.zagros.example.org/api/routes
   ```

   If a rule names `All`, or a route lists the `All` group's id in `groups` with an empty `access_control_groups`, the key would grant that access: change the rule or route first.
2. **Create a group with no members and no rule** under a plausible name, and keep its `id`:

   ```bash
   curl -sS -X POST -H "Authorization: Token $ZAGROS_NB_API_TOKEN" -H "Content-Type: application/json" \
     -d '{"name": "replica-sync"}' https://mgmt.zagros.example.org/api/groups
   ```

3. **Mint the key** with that group as its only auto-group, reusable, with no usage limit and no expiry (`usage_limit: 0`, `expires_in: 0`): NetBird refuses a used-up or expired key without recording an event, so a limit or an expiry would let a use go unseen. NetBird returns the key's value once, in `key`: write the response straight into the goatnet's secret store and keep the `id` (the key's NetBird id, not secret):

   ```bash
   curl -sS -X POST -H "Authorization: Token $ZAGROS_NB_API_TOKEN" -H "Content-Type: application/json" \
     -d '{"name": "replica-enroll", "type": "reusable", "expires_in": 0, "auto_groups": ["<group id>"], "usage_limit": 0, "ephemeral": false}' \
     https://mgmt.zagros.example.org/api/setup-keys
   ```

   The watch reports each declared key's validity and expiry (`goat_decoy_issued_key_valid`, `goat_decoy_issued_key_expiry_timestamp_seconds`). `DecoyIssuedKeyExpiring` warns when NetBird no longer holds a key valid, or 30 days before an expiry, if a key was minted with one: mint a new key, plant it and record its digest, then retire the old one.
4. **Record its digest.** With the seed and the key resolved from the secret store for the one command (`ops/scripts/with-secrets` on a goatnet that keeps them in 1Password):

   ```bash
   python3 ops/decoy/decoy.py digest --value-env ZAGROS_DECOY_NB_SETUP_KEY
   ```

   Add the printed digest to `deception_issued` in the goatnet's `deception.yml`, and add the entry (`credential: netbird-setup-key`, `value_env: ZAGROS_DECOY_NB_SETUP_KEY`, `management_url`) as in the design doc's declaration section. The deploy refuses an entry whose key's digest is not listed.
5. **Turn on the issued watch** on one host that reaches the management API: `decoy_issued_watch_enabled: true`, `decoy_issued_watch_api_url`, `decoy_issued_setup_key_ids: ["<key id>"]` and `decoy_issued_watch_token: "{{ lookup('env', 'ZAGROS_DECOY_WATCH_NB_TOKEN') }}"`. The token belongs to the `decoy-watch` identity, a service user of its own, so it is revoked and audited apart from every other token; record the person who owns it in the goatnet's records when it is minted:

   ```bash
   ops/scripts/netbird-service-identities.py zagros --mint
   ```

6. **Deploy** as in step 5 of turning the layer on, with `ZAGROS_DECOY_NB_SETUP_KEY` and `ZAGROS_DECOY_WATCH_NB_TOKEN` resolved in the same environment as the seed. Every later run of the decoy play needs the key resolved the same way; without it the run stops and names the variable. The play runs the watch once and fails if it cannot read NetBird's audit events, and with `decoy_prometheus_url` set it fails unless Prometheus holds `goat_decoy_issued_touches_total`.
7. **Prove the page** with a second key minted the same way (step 3) and declared in `decoy_issued_test_setup_key_ids`, then deploy. Enroll a throwaway peer with it from a container, expect a `decoy_touch` line with `"test": true` from `goat-decoy-issued-watch` and a `DecoyTouched` page with `kind="setup-key"`, `test="true"` and a summary that starts `TEST`, and check the peer is in the empty group only. Then delete the peer, remove the test key's id from `decoy_issued_test_setup_key_ids` and deploy, and only after that delete the test key: the installed watch reads every declared id on each pass, and an id NetBird no longer holds fails the pass for every key. Confirm the next pass completes (`journalctl -u goat-decoy-issued-watch` shows no `decoy_issued_watch_error` after the deploy). The test pages the on-call operator; tell them first.

## Listeners, bait files and rotation

The decoy listeners run on the responder host under drawn unit names; the deploy's last task prints them with their ports. `deception_listeners` turns them on, and `bait-file` entry points plant the files whose credentials lead to them (design: [Decoy listeners](../design/deception-layer.md#decoy-listeners), [Bait files](../design/deception-layer.md#bait-files)). The control machine needs the Go toolchain: the deploy builds the listener there.

Drawn placements change every `deception_rotation_days` at the first deploy of a new period ([Stochastic placement](../design/deception-layer.md#stochastic-placement)). Run the decoy deploy once in each period; nothing runs it on a schedule. The run removes earlier periods' files and units, and the listeners keep the previous period's port.

To prove a kind from a mesh peer, tell the on-call operator first, then use a credential from a planted bait file: `ssh -p <port> <user>@<decoy host>` for `ssh`, `psql "host=<decoy host> port=<port> user=<user> dbname=<db>"` for `postgres`. Expected: a refusal, one `decoy_touch` line with `capture: true`, a `DecoyTouched` page with that kind, and the count on the "Deception layer" dashboard.

## Turning it off

Set `deception_enabled: false` and stop the responder:

```bash
sudo systemctl disable --now goat-decoy-responder goat-decoy-egress-deny <the listener units the last deploy printed>
sudo rm /etc/traefik/dynamic/goat-decoy.yml
```

Stop the issued watch the same way where it runs, and revoke the decoy setup keys (`PUT /api/setup-keys/<id>` with `"revoked": true`):

```bash
sudo systemctl disable --now goat-decoy-issued-watch.timer
sudo rm /etc/systemd/system/goat-decoy-issued-watch.service /etc/systemd/system/goat-decoy-issued-watch.timer
```

Remove the two `mesh_coredns_decoy_*` values and run the mesh DNS play. Planted files stay until they are deleted by hand; `decoy.py check` still recognizes them.

## Rotating the seed

A new seed changes every tag, so every planted path and every decoy host name changes. Remove the old planted directories (find them with `decoy.py check` under the old seed), store the new seed, replace each digest in `deception_issued` with `decoy.py digest` under the new seed, and deploy again.
