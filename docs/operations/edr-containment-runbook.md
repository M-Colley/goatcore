# Endpoint detection containment runbook

What to do with one suspect peer, from the page to its removal from the mesh. The response ladder has three rungs: page, isolate, revoke. Each rung is run by an operator; nothing here moves a peer automatically. Design: [endpoint-detection.md](../design/endpoint-detection.md#contract-3-the-response-interface). Decisions: [ADR 1338](../adr/1338-endpoint-detection-runs-existing-sensors-behind-goat-contracts-and-a-goat-rust-sensor-replaces-them-on-measured-parity.md), [ADR 1091](../adr/1091-quarantine-isolation-lane.md) (isolation), [ADR 1031](../adr/1031-credential-revocation-mesh-first-offboarding.md) (revocation).

The `goat edr respond` commands that will run each rung and write its record are designed, not built. Until they are, each rung below uses the built commands it will call, and the operator writes the record by hand ([Record every action](#record-every-action)).

| Rung | Effect | Undo | Command today |
|---|---|---|---|
| Page | The on-call operator is told; no access changes | n/a | Alertmanager pages on the alert |
| Isolate | The peer leaves every group and enters `<PREFIX>-QUARANTINED`. It keeps only TCP 443 and DNS to `INFRA`, and loses the fabric ports | Release restores its groups | `goat admin members move ... --to QUARANTINED --strip-others` |
| Revoke | The peer is deleted from the mesh and the host's SPIRE agent is banned and its entries deleted | A fresh enrollment | `goat admin peer cut`, then `spire-server agent ban` and `entry delete` |

## 1. The page

Pages that can lead here today: `DecoyTouched` ([decoy-layer-runbook.md](decoy-layer-runbook.md)), the enrollment alerts in `ops/compose/mgmt-host/monitoring/rules/admit-ioc.yml`, and an auditd record found in OpenObserve. Once the goat layer is built, a finding from a rule in `active` mode pages too, and names the rule, the workload's SPIFFE ID and the peer.

1. **Name the peer.** `goat admin peer ls` lists every peer with its id, mesh address (`MESH IP`), name and groups; the row whose `MESH IP` is the page's address names the peer. `goat admin peer ls --json` gives the same as `id`, `mesh_ip`, `name` and `groups`.
2. **Write down its groups now**, before anything moves: `goat admin peer ls --json` and keep the peer's entry with the incident record. Release on a goatnet that warrant does not govern restores from this list.
3. **Choose the rung.**

   | What you know | Rung |
   |---|---|
   | Unexplained, with no sign that someone controls the peer | Stay at page. Watch the peer (the microscope watch lens, ADR 1090) and its flow logs |
   | Signs that the peer acts for an intruder, and the investigation needs it reachable and logged | Isolate |
   | The peer must be off the mesh this second, or the compromise is confirmed | Revoke |
   | The identity has administrative rights (Ory `PLATFORM-ADMIN` or `IAM-ADMIN`) | Revoke and rotate. An administrative account is never only isolated (ADR 1091) |

Isolation is silent by design: the peer sees ordinary failures, and every attempt it makes on TCP 443 lands on the logged web gates. Tell no one outside the incident that the peer is isolated.

## 2. Isolate

Check first whether warrant governs the goatnet's membership: `ops/warrant/membership/<scope>/_scope.yaml` says `converge: enforce`. The command below says so too when you run it without `--apply`.

**On a governed goatnet**, isolation is a `hold: quarantine` entry, applied by the converger ([warrant-runbook.md](warrant-runbook.md)):

```bash
goat admin members move --from <one of its groups> --to QUARANTINED \
  --handle <peer id> --strip-others --write-entry \
  --reason "<finding or alert>: <why>"
```

Commit the file the command prints and open a pull request: the peer's existing entry file when it already has an entry, otherwise `holds.yaml`. CI proves the change a narrowing, so one owner approves it at once; then deploy the file. The entry's `expires:` is its review date, seven days out unless `--expires YYYY-MM-DD` sets another. Write that date in the incident record. CI rejects the entry once the date passes, and `ops/warrant/expire.py --apply` deletes an expired hold from its file. The peer is released when that change is approved, merged and deployed, as for any release (section 3). If isolation is still needed, open a pull request before that date that moves `expires:` and says why and who asks. If the peer must be off the mesh before that lands, revoke it (section 4) and still write the entry, so the record exists.

**On a goatnet that warrant does not govern**, the move is written live. Run it once without `--apply`, read the plan, then run it with `--apply`:

```bash
goat admin members move --from <one of its groups> --to QUARANTINED \
  --handle <peer id> --strip-others
goat admin members move --from <one of its groups> --to QUARANTINED \
  --handle <peer id> --strip-others --apply
```

The plan must list exactly one peer. `--apply` writes an operator-action audit event.

For a peer a person owns, the move first reads the owner's Ory roles live. When that lookup fails, the move refuses before it changes anything: revoke the peer instead (section 4).

**Check it.** `goat admin peer ls` shows the peer in `QUARANTINED` and `All` only. If it shows another group, removing that group failed part way. Running the same command again does not finish the job: it finds the peer already in `QUARANTINED` and strips nothing. On an ungoverned goatnet, remove each remaining group with `goat admin members move --from <remaining group> --to QUARANTINED --handle <peer id> --apply`, which drops the peer from that group; on either kind, revoking the peer (section 4) also ends it. A command that succeeds is not proof of isolation; only this check is. Isolation changes the mesh, not the host: processes on the host keep running, and certificates it holds stay valid until they expire, with no fabric port to use them on.

## 3. Release

Release only when the investigation has explained the evidence.

- **Governed goatnet:** revert the commit that added the hold (`git revert <sha>` in a pull request) and deploy the file. The peer gets back the entry it had before when the converger next applies. Where it had none and a person in `_baseline.generated.yaml` matches it, it gets that person's `handset` or `device` list; a list the file leaves out (a person with `handset_limit: 0` has no `handset` list) is empty, so no managed group comes back. Only when no person matches does it get its key's defaults. Then check it: the groups `goat admin peer ls` shows, leaving out `All` and any other group the converger does not manage, must be exactly those groups. A deploy that succeeds is not proof: while `goat warrant pause` is in force on the scope, the converger only reports and the peer stays in `QUARANTINED`. Resolve the pause or any convergence failure before you record the release.
- **Ungoverned goatnet:** move the peer back into the first group on the list kept in step 2 other than `All`, then add the remaining groups from the list in the admin dashboard. The destination must be a group an enabled policy names; the move refuses any other, `All` included where no enabled policy names it, and leaves the peer in `QUARANTINED`:

  ```bash
  goat admin members move --from QUARANTINED --to <first group> --handle <peer id> --apply
  ```

  `goat admin peer ls` must then show exactly the groups on the list.

## 4. Revoke one peer

Revocation here acts on one peer and one host. It does not end a person's access: that is principal revocation, below.

1. **Cut the peer from the mesh.** Its WireGuard tunnel drops at once. The selector must match exactly one peer; use the id from `goat admin peer ls`.

   ```bash
   goat admin peer cut <peer id> --dry-run
   goat admin peer cut <peer id>
   ```

2. **Ban the host's SPIRE agent** on the site's SPIRE server host. The agent's ID is `spiffe://<trust domain>/agent/<inventory host name>`.

   ```bash
   docker exec spire-server /opt/spire/bin/spire-server agent show -spiffeID spiffe://<trust domain>/agent/<host>
   docker exec spire-server /opt/spire/bin/spire-server agent ban -spiffeID spiffe://<trust domain>/agent/<host>
   ```

   The server then refuses the agent, so the host's workloads get no new SVIDs. The deploy play and the spire-trust-sync rescue both refuse to mint a join token for a banned node (`ops/ansible/roles/spire/tasks/agent-svid.yml`, `ops/ansible/roles/spire/tests/trust-sync-rescue-test.sh`).

3. **Delete the host's workload entries**, so no identity stays registered under that node:

   ```bash
   docker exec spire-server /opt/spire/bin/spire-server entry show -parentID spiffe://<trust domain>/agent/<host>
   docker exec spire-server /opt/spire/bin/spire-server entry delete -entryID <id>
   ```

   Run `entry delete` once for each entry the list shows, and keep the list with the incident record.

SVIDs already issued stay valid until they expire: one hour for workload SVIDs at the role's default (`spire_default_svid_ttl`). goat has no certificate revocation list ([ADR 0407](../adr/0407-internal-x509-ca-for-service-tls.md)); the mesh cut in step 1 is what stops their use at once.

**Principal revocation** ends a person's or system's access everywhere: every peer of the handle, its Ory identity and its fabric grants ([ADR 1031](../adr/1031-credential-revocation-mesh-first-offboarding.md)). It is a separate decision. Before running it, list every peer the handle holds (`goat admin peer ls`, names that start `peer-<handle>`) and name each in the incident record, because all of them go:

```bash
goat admin onboard <handle> --env <env> --revoke
```

Pass `--env <env>` when the handle's manifest is `ops/operators/<env>/<handle>.yml`; leave it out only for a flat `ops/operators/<handle>.yml`.

**Undo.** Re-admission is a fresh enrollment: lift the ban with `spire-server agent evict -spiffeID <the agent>`, enroll the peer again, and run the host's deploy play, which recreates its entries.

## Record every action

Until `goat edr respond` writes the `goat.edr.response/v1` record, write one record per rung into the incident, with the same fields: the time, the operator, the peer, the finding or alert, the rung, the reason, the groups kept in step 2 (for isolate), and the result. For revoke, add the SPIRE entry ids deleted.

## With the site cut off

`goat admin members move` on an ungoverned goatnet, `goat admin peer cut` and the `spire-server` commands call only the site's NetBird management server and SPIRE server, so they work with the site's wide-area link down. On a governed goatnet the hold entry needs its pull request merged and the file deployed; when that cannot happen in time, revoke the peer and write the entry once the link is back. For a peer a person owns, the move also needs the live Ory lookup of section 2; when the outage makes Ory unreachable, the move refuses, and revocation is the rung that works.
