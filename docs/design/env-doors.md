# Env doors — cross-env management without switching the laptop's mesh

**ADR:** [1117](../adr/1117-per-env-doors-cross-env-management.md) · **Status:** Tier 1 live (proven 2026-08-08); Tier 2 first lane **LIVE** (zenoh-door, ZAGROS, deployed + verified 2026-08-09 — M-105, track `aggregator-golive`); SSH lanes still designed-not-built · **Track:** `env-doors`

## Problem

The operator laptop's NetBird profile is a machine-global singleton: one
profile active at a time, flipping it cuts every other session off their
mesh (`.envrc.local.d/50-mesh-node-access.envrc` documents the
announce-on-bus discipline; F-269 documents the drift failure mode). All
goatnets allocate peers from the same `100.64.0.0/16`, so concurrent
membership in two meshes is a routing collision, not a client limitation.
Result: deploys to different goatnets serialize on the
profile, and concurrent Claude sessions stall.

## Principle

**Overlay membership stays on hosts that are permanently in exactly one
mesh. The laptop selects the env per-connection, not per-machine.** Every
door leads into exactly one goatnet and touches only that goatnet's
infrastructure — there is no cross-env path anywhere in this design, and
env isolation is unchanged. The laptop's mesh profile becomes a tool for
interactive mesh work, not the deploy transport.

Fleet reach inside an env is one `ProxyJump` deeper: the door lands on a
mgmt host, which is a mesh peer of its own goatnet and reaches the rest of
that fleet by the same mesh IPs the inventories already use.

## The door registry — established at standup, not hand-rolled

A goatnet is deployable off-profile only once its rows are in the door
inventories, and those rows were hand-maintained — so a fresh goatnet had none.
The door is now part of the golden path.

`ops/ansible/inventory/doors.yaml` is the source of truth — one entry per
goatnet declaring its door transport. `ops/scripts/generate-door-inventory.py`
renders each goatnet's rows into the two door inventories (`doors.ini`,
`doors-groupvars.ini`), and `goat-standup.sh` runs it as a phase-1
gate, so a goatnet is door-reachable by construction. `env-door.sh` holds no
goatnet: each time it runs it reads the door's instance, region, port, user and
landed host from the registry (`generate-door-inventory.py --arm <goatnet>`),
and opens it under the AWS profile the checkout declares (`GOAT_AWS_PROFILE`,
else `deploy.aws_profile` in `ops/goatbuilder/goatbuilder.yaml`). The generator **adds, never
reformats**: a goatnet already present (the legacy hand-written zagros / zagros-prod
blocks, with their own comments) is left untouched; only a goatnet missing from a
file gets its block appended. The golden-path linter runs `--all --check` as a
drift-gate. The rendered inventories are tracked by the overlay, so the
generator records what it writes as the stand-up's own (`ops/scripts/lib/standup_written.py`):
the source-of-record check of the run's next play names them to commit to the
overlay instead of refusing them. **Built.**

The registry carries each management host's mesh address (`mesh_ip`), as the
group_vars and the mesh inventory do. `standup-mesh-record.py` (standup phase 8,
join-node phase 10) writes all three: it updates a listed host's `mesh_ip` under
its goatnet's door, a joiner's under its founder's (`join_founder_site`), and,
for join-node (`--add-missing`), adds a joiner's node to its founder's door with
`gv_group: <site>_hosts` (the site's name with `-` as `_`, as the door lookup reads it; the refusal for a joiner with no door names the group the same way), so the joiner's first run finds its door. A site
with no door, and no founder's door, is left as it is: declaring a door is the
goatnet's. **Built.** Not built: the generator adds, never reformats, so a mesh
address that changes on re-enrolment reaches `doors.yaml` but not a host line
the door inventories already carry.

**How the driver decides, per goatnet** (`deploy-component.sh`, in this order):
the mesh when every host the run reads (the pinned groups' hosts that carry the
component, or the `--node` machine; a play rollback with `--node` reads its
whole group) answers there on its SSH port within three seconds, whatever the
laptop's NetBird profile is called; the mesh too when the profile *is* that
goatnet with `Management: Connected` and the mesh inventory has no address for
those groups; otherwise the door when the registry has one; otherwise, or when
that door does not open, the mesh when some of the hosts answered there;
otherwise the base inventory row. `GOAT_MESH_PROBE=0` asks no host and goes by
the profile. `goatbuilder` decides by the profile or the goatnet's first mesh
host; the rule above is **designed, not built** there. Since 2026-10-27 every
management host's base row carries its mesh IP, and a CI gate
(`ops/ci/check-goatnet-addresses.py`) refuses any inventory row that addresses a
management host elsewhere, and any use of a bad-day address (the
`breakglass-path` entries in `group_vars`) outside its declaration.

**The deploy confirms the host's name before it writes.** Over the transport it
chose, `deploy-component.sh` reads `/etc/hostname` on every host of the run, all
its groups or the `--node` machine, and compares it with the inventory name,
which `mgmt-host-baseline.yml` set it from (`ops/scripts/lib/host_identity.py`).
It does this before the first write of a deploy or a rollback, and again before
each later group, after a dropped connection, and before the ledgers are read, a rollback's result included.

| A host | Deploy | Rollback (both modes) | Verify |
|---|---|---|---|
| gives another name, answers with no readable name (a refused login, a full or read-only disk) | the run stops, nothing is written | the run stops, nothing is written | not converged; its ledger row does not count |
| does not answer | its group gets no play; other groups go on; `--group <group> --node <host>` deploys to one that answers | the others are rolled back; it is named as left behind, exit non-zero | not converged |
| does not answer and does not carry the component | left out, no effect on the result | left out, no effect on the result | left out, no effect on the result |
| is declared and not built: its address is the placeholder `TBD_...` | named and left out, the others are deployed, exit non-zero | named and left out, the others are rolled back, exit non-zero | not converged |

A host carries the component unless `single_homed_role` or `one_host_var` places
it on another. An empty, missing or unresolvable address is a host that does not
answer, and `--node` on a host that is not built is refused with that reason.
When a name stops the run, the message names that host and gives `--group
<group> --node <host>` with the confirmed hosts, to go on with those. A name
that changes after the first write stops the run there: the groups before it are
done, and no later one is touched. **Built** in `deploy-component.sh`, tested by
`tests/deploy-component-host-identity.bats`; **designed, not built** in
`goatbuilder`.

**One image per group after a play rollback.** With `--node`, a `rollback_via:
play` rollback reads the newest ledger row of the group's other hosts first. It
refuses when one of them was rolled back to another image, and names both images
(GB-554). It also refuses when one of them cannot be read. `--to
<image>@sha256:<digest>` names the image for the machine. It is accepted only
when the ledger rows just read name that repository and digest; another image
goes through a deploy and its ladder. When the others were already rolled back
to two images, the image it names is taken. When the machine has moved and the
group is on different images, the output names each host and its image. A
rollback that leaves a host behind prints that option with the image. **Built**
in `deploy-component.sh`; `goatbuilder rollback` has no `--node`.

**`door-open.sh` closes only a session it started.** That is a listener in the
process group of the door it recorded. Any other listener on the port is left
alone and the door is refused, also when the host behind it gives no name, or
when another session takes the port while the door starts. `--close` is the
operator's own word and also stops a session-manager process on the port.
`door-proxy.sh` uses the recorded listener only while the registry still names
the same target. **Built**, tested by `tests/door-open-close.bats` and
`tests/door-proxy-reopen.bats`.

Two transport types:

| type | when | door lands on | env-door.sh opens it |
|---|---|---|---|
| `ssm` | mgmt host reached through a cloud mesh peer over SSM | `127.0.0.1:<port>` (port-forward); other mgmt hosts jump through it | yes |
| `tailscale` | no goatnet since 2026-10-27; the generator still renders it for history | the Tailscale IP, no port-forward | no |

Tailscale is not a door. It is the bad-day path onto a break-glass node or
management host when the mesh is down (ADR 1114 §4,
interim), and an address on it is reachable from one operator's machine, not
from every deployer's. Every goatnet's door is now `ssm`; who may use the tailnet, and for what, is
tailscale-rescue-access.md.
`goatbuilder doctor` refuses an environment whose only door is not `ssm`.

A goatnet that is not also in the base `mgmt-hosts.ini` is used standalone, so
its `doors-groupvars.ini` block carries `router_role` itself (the ADR-1084 §D3
admin-write guard reads it); an `ssm` goatnet in the base inventory inherits
that from the base inventory loaded first. A missing registry entry stops the
standup with the transport fields to declare.

## Tier 1 — SSM port-forward via the env's cloud mesh peer (LIVE)

Each goatnet with a cloud instance that is *also* a mesh peer gets a door
for free: SSM `AWS-StartPortForwardingSessionToRemoteHost` on that
instance forwards a laptop-local port to the mgmt host's mesh `:22`. SSH
authenticates end-to-end with the laptop's own key — the cloud peer only
moves ciphertext. No server-side changes; IAM-audited per session.

```bash
ops/scripts/env-door.sh <env>          # opens the tunnel (foreground)
ssh -p <port> <user>@127.0.0.1         # you are on that env's mgmt host
ssh -o ProxyJump=<user>@127.0.0.1:<port> <user>@<peer-mesh-ip>   # fleet
```

### Door registry

Local port is stable per env so ssh_config / inventories can be static.

| env | local port | door peer (SSM target) | region | lands on | user |
|---|---|---|---|---|---|
| `<goatnet>` | one stable port per goatnet | the goatnet's cloud mesh peer (its instance id) | the peer's region | the goatnet's management host, by mesh IP | that host's operator user |

The live rows are `ops/ansible/inventory/doors.yaml` and the inventories rendered
from it. A goatnet with no cloud mesh peer has no Tier 1 door.

### Verified (dry run)

With the laptop's NetBird parked on one goatnet the whole time and unaffected
afterward: both public relay doors answered concurrently (TLS through rathole to
each mgmt host's Traefik); concurrent SSH through both SSM doors landed on both
management hosts in the same instant, no profile switch; one `ansible-playbook`
run (ping + facts) against both goatnets in a single inventory passed.

This also confirms both meshes' ACLs admit cloud-peer → mgmt-host `:22`.

### Deploying a service through a door (the group_vars problem)

A door reaching the host is not the same as a door that can *deploy* to it.
Until 2026-08-12 there was no supported path for a service that templates from
`group_vars`, and the two obvious ones each fail for a different reason:

| inventory | reaches the host | resolves `group_vars` | why not |
|---|---|---|---|
| `doors.ini` | yes | **no** | Uses deliberately different group names (`zagros_prod_door_hosts`) so host-level plays cannot inherit site vars. A service deploy through it templates from role defaults and ships the wrong config, quietly. |
| `mgmt-hosts-mesh.ini` | yes | yes | Rides the laptop's NetBird tunnel — and **the netbird profile is one shared resource across every concurrent session**. Flipping it to deploy zagros-prod cuts every other session off ZAGROS. That is the whole reason doors exist. |

So a service deploy off-profile meant hand-rolling a local override inventory
each time, uncommitted and unreviewed (done exactly that way during the
`machine-mesh-alignment` portal deploys).

**`inventory/doors-groupvars.ini`** is that override, made supported. It is the
same hosts in their **real** groups carrying only door connection vars — the
identical shape `mgmt-hosts-mesh.ini` already uses for the mesh transport.
Three siblings, one pattern: `mgmt-hosts.ini` owns group membership and site
facts; a transport file layered after it overrides *only* `ansible_host` /
`ansible_port` / `ansible_user` / `ansible_ssh_common_args`.

```bash
ops/scripts/env-door.sh zagros-prod &          # open the door first
cd ops/ansible
OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES aws-vault exec usareur-af --no-session -- \
  ../scripts/ansible-preflight.sh \
    -i inventory/mgmt-hosts.ini -i inventory/doors-groupvars.ini \
    portal-deploy.yml -e target=zagros_prod_hosts
```

Base inventory **first** — it supplies group membership (hence `group_vars`)
and `router_role`, which the ADR 1084 §D3 admin-write guard reads. Never pass
`mgmt-hosts-mesh.ini` in the same run: two transport overrides for one host
means whichever loads last silently wins, and the symptom is an unreachable
host rather than a mis-ordered command.

Two footguns worth knowing, both cost time when learned the hard way:

- **`group_vars` resolve relative to the PLAYBOOK directory**, not the
  inventory's. Running a playbook from outside `ops/ansible/` silently yields
  `site_id` undefined even though `ansible-inventory` (run from `ops/ansible/`)
  shows it defined. Run from `ops/ansible/`.
- **`doors.ini` alone now fails the §D3 guard rather than mis-deploying** — its
  groups carry no `router_role`, and an admin-mutation play targeting several
  such hosts refuses. That is the guard working: the run that would have
  templated from role defaults stops instead of shipping.

Verified live against a production management host, with the laptop's
NetBird profile on another goatnet throughout and untouched: the run resolved
the target's `site_id`, `site_dns_zone` and `router_role` from the base inventory
and its transport from the door file.

`env-door.sh` takes each door's port and user from the registry; both door
inventories restate them, so the script asserts agreement on every run and **refuses to open** a
door whose inventories disagree — a mismatch otherwise surfaces as
"unreachable", or connects somewhere unintended.

### Limits (Tier 1)

- Needs `aws-vault exec usareur-af --no-session` + `session-manager-plugin`
  on the laptop; keychain may prompt once per boot.
- The door peer instance must be up; it is a per-env single point for this
  path only (mesh and LAN paths are untouched fallbacks).
- One tunnel per (env, target); fleet fan-out rides `ProxyJump` through
  the landed mgmt host, so a tunnel per env is enough.
- **SSM sessions idle-timeout (~20 min default)** — a door with no traffic
  closes itself. A closed
  local port means re-run `env-door.sh`, not that the path broke.
  `deploy-component.sh` re-opens the door itself before each group's play
  and before it reads the ledgers (two attempts each), and runs a play once
  more when it lost its connection (`UNREACHABLE`, a reset or closed
  session); a failed task is never retried. `GOAT_DEPLOY_TRANSPORT_RETRY=0`
  turns the retry off (`tests/deploy-component-transport.bats`).
- **Closing a door stops the whole door.** `door-open.sh` starts `env-door.sh`
  as its own process group, and `door-open.sh <env> --close` (and the
  replacement of a stale session on open) stops that group. A door opened
  before that leaves a `session-manager-plugin` listening on the local port,
  which `--close` finds by the port and stops. `--close` then confirms the port
  is free and exits 1, naming the pids, when something that is not a door
  still listens there. **Built**, tested by `tests/door-open-close.bats`.
- **A door is open when SSH answers through it, not when its port listens.**
  The SSM hop can hold the local port while nothing answers behind it: the
  connect succeeds and no byte follows, so an `ssh` or an Ansible run hangs at
  the banner. `door-open.sh` reads the SSH identification line (`SSH-2.0-…`)
  through the door with a 15 s bound (`DOOR_BANNER_TIMEOUT`). On open, a fresh
  door that gives no banner is closed and opened once more; a second silent
  door is refused with GB-006 and closed. `--status` reports a listening door
  with no banner as stale and opens nothing. **Built**, tested by
  `tests/door-open-close.bats` with a stub door that accepts and never speaks.
- **A door is open when it lands on its target.** `door-open.sh` reads
  `/etc/hostname` through the door and compares it with the target `doors.yaml`
  names. On another name it replaces a door it started itself; a listener it did
  not start is left alone, and the open is refused, naming the host that
  answered. A fresh door that lands elsewhere is closed and refused. `--status`
  reports the host that answered. **Built**, tested by
  `tests/door-open-close.bats`.
- **A door that dies mid-run is reopened by the next connection.** A host that
  jumps through an ssm door has `ops/scripts/door-proxy.sh <env> <port> <user>
  %h %p` as its ProxyCommand (`generate-door-inventory.py` writes it; the path
  is relative to `ops/ansible`, where every run that reads the door inventories
  starts). Before the `ssh -W` hop it reads the SSH identification line through
  the door with a 5 s bound, and once for each new listener it reads the host's
  name; when no line comes back or the name is not the target's, it runs
  `door-open.sh <env>`
  (reuse or replace), detached and under one lock per door, so parallel
  connections share one reopen and the reopen completes even when the ssh that
  started it times out. A door that does not reopen within 120 s fails the
  connection with exit 255, which Ansible's `[ssh_connection] retries` (3, with
  `ConnectTimeout=10`, `ops/ansible/ansible.cfg`) retries. The hop
  itself sends a keepalive every 15 s and ends after four without an answer, so
  a door that stops passing data without closing costs a run a minute and a
  retry. `door-open.sh` runs
  inside an aws-vault subshell, where `with-aws` uses the credentials already
  in the environment. **Built**, tested by `tests/door-proxy-reopen.bats`
  against a stub door whose forward is killed between connections.
- **The landed host reopens a dead door the same way.** The door host itself
  (`ansible_host=127.0.0.1 ansible_port=<door port>`) is reached straight at
  the forward's local port, with no ProxyCommand, so a forward that dies
  mid-run still fails the connections to that one host. It gets the same
  check-and-reopen before connecting: a ProxyCommand that checks the door the
  way `door-proxy.sh` does and then connects to the local port itself.
  **Designed, not built.**
- AWS API is in the connect path. Island-mode or AWS-down means Tier 1 is
  down — same failure domain as enrollment, not worse.

### A LAN jump as stopgap

A goatnet with no door in either tier can be reached by one `ProxyJump` through
a management host of another goatnet that shares its LAN, without touching the
laptop's profile. For a service deploy this obeys the group_vars rule above —
base inventory first for membership, a transport-only override second. It is a
stopgap, not a door: it inherits the jump host's availability, so it dies with
the site the way a real door would not. That is the argument for the Tier 2 SSH
lane or a cloud peer, not against it.

**A half-alive host on its own mesh — F-263.** A host answered `:443` from a
mesh peer but timed out on `:22`, and could not reach its own CoreDNS on its
mesh IP while loopback worked. Cause: tailscale at `netfilter-mode=2` installs
`ip saddr 100.64.0.0/10 iifname != "tailscale0" drop`, and netbird's mesh sits
inside that range while arriving on `wt0`. Bridge-network containers survived
because their traffic is DNAT'd through FORWARD and never reaches INPUT, which is
why the host looked half-alive. `tailscale set --netfilter-mode=off` restored
it; the codified fix is `tailscale-netbird-coexist.yml` over the
`tailscale_netbird_hosts` group.

## Tier 2 — mTLS lane through the relay ingress (first lane as-built)

Every goatnet's relay `:443` already carries TLS through rathole tunnels
to the mgmt host's Traefik (relay-ingress-dispatch.md,
ADR 1085) — verified live for both zagros and zagros-prod in the dry run. The
lane shape: a Traefik **TCP router** on the enrollment entrypoint,
`HostSNI('<lane>.<zone>')`, TLS-terminated with
`RequireAndVerifyClientCert` against the offline CA
(`ops/enrollment/ca/dev/`), forwarding to a host-local TCP port. Client
side is a TLS wrap with the client cert. This is the
public-mtls-crutch-tier.md gate (ADR 0843)
applied to one TCP route — same hard-gate posture, no new subsystem.

Properties: no AWS API at connect time; works for any goatnet with relay
ingress (including one with no Tier 1 door); fail-closed to
non-holders of a CA-signed client cert, so the public surface does not
widen in practice.

Revocation: designed, not built. Traefik accepts any client certificate the
offline CA signed; it reads no CRL, here or in the crutch tier. Built: the
crutch tier's refresh script installs, in the file the Traefik container
mounts, only a current CRL signed by the issuer of client certificates (the
offline intermediate, or the root where none is placed) with a CRL number above
the installed one. That file is mounted on its own, so a container keeps the
file it started with after each replacement; enforcement, when built, mounts
the directory. Also designed, not built: refusing a delta or a scoped CRL (a
deltaCRLIndicator or issuingDistributionPoint extension), which would be taken
as the full list today.

### As-built: the ZAGROS zenoh-door lane (2026-08-09, track `aggregator-golive`)

The first built Tier 2 lane carries **zenoh, not SSH** — the CF-7 hosted
aggregator's cross-env leg
(consistency-foundation.md §7.8 as-built),
operator-decided 2026-08-09. **Deployed + live-verified same day
(M-105):
certless refused (`TLSV13_ALERT_CERTIFICATE_REQUIRED`), all five relay legs
land on the lane terminus, the inner zenoh-router TLS handshake completes
through it, and the aggregator's ZAGROS session runs on it in steady state.**
Four layers:

1. **DNS:** `zenoh-door.zagros.example` A round-robin directly at the 5
   relay EIPs (`terraform-zagros/main.tf`, the `intake` shape).
2. **Relay:** explicit haproxy SNI pin to zagros-a's rathole tunnel
   (`ops/ansible/inventory/zagros-goat-relay-alias.ini`) — fail-closed, never
   the `balanced` pool, per the build note below.
3. **zagros-a:** Traefik TCP router on the `enrollment` entrypoint,
   `HostSNI` + `zenoh-door-mtls` TLS option (`RequireAndVerifyClientCert`
   against the offline dev CA — the same root that signs ZAGROS's zenoh
   leaves, installed from the on-host zenoh stack copy), forwarding raw to
   the router's `tls/:7447` at the mesh IP
   (`traefik-acme/mgmt-dynamic.yml.j2`, gated
   `zenoh_door_ingress_enabled`, group_vars/zagros_hosts).
4. **Client:** the `zagros-door` haproxy sidecar in the aggregator compose
   (consistency-console role, aggregate mode; the federation-proxy
   pattern) — accepts the console's zenoh TLS stream on `:17447` and
   carries it inside the outer client-cert TLS to all five ZAGROS relays,
   first-healthy leg carries.

The zenoh mTLS session (subscribe-only leaf, verify-at-read against ZAGROS's
CA) rides **inside** the lane unchanged end-to-end — the outer hop decides
who may reach the port, never who may read the fabric. Failure mode: lane
down ⇒ the aggregator renders ZAGROS **indeterminate-with-age**, never
green, never absent.

The SSH lane variant (`ProxyCommand` wrap to a host's sshd) remains
designed-not-built; it reuses layers 1-3 verbatim with sshd
as the backend.

Build notes recorded so they aren't relearned (all three honored by the
zenoh-door lane):

- An unknown SNI lands on whichever backend the relay pool currently favours
  A built lane must use an **explicit SNI pin** at the
  relay haproxy (like `intake` / `federation-*`), never the `balanced`
  pool.
- Rathole lands on Traefik's **enrollment** entrypoint `:8443`, not
  websecure — the TCP router belongs on `enrollment`.
- Server cert: the apex LE cert does not cover lane names; the lane router
  declares its own `tls.domains` anchor so the `le` resolver mints a
  dedicated DNS-01 cert (the declare-once rule in the dynamic config
  header).

## Break-glass

Profile switching remains valid and unchanged: announce on the session bus
(`ops/work/work bus warn ...`), minimize hold, flip back — per
`50-mesh-node-access.envrc`. Doors are additive; no path was removed.

## Relation to the endgame

Pull-based convergence (ADR 1109, [fleet-management.md](fleet-management.md))
removes the laptop from routine deploys entirely; doors then remain as the
interactive/break-glass reach. Doors are the bridge, not a rival design.
