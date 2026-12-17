# Tutorial 3 — A federation boundary node for ally and partner sharing

You will stand up a **federation boundary node**: a dedicated router that lets your goatnet
release chosen data to an ally or partner who runs their own goatnet, under
their own authority, without either side joining the other's network. You
declare the peering, exchange packages with the counterparty through the
peering directory, and converge the edge, ending at an acceptance gate that proves data crosses in the agreed
direction and nothing else does. You rehearse the plan on your laptop first;
the live run needs the counterparty, so it is the one tutorial you cannot finish
alone.

| | |
|---|---|
| Audience | A platform admin who has finished tutorial 2, or who runs an existing goatnet, and has a counterparty ready to peer |
| Time | The rehearsal: a few minutes. The real run: days, most of it waiting on the counterparty to publish their package |
| You need | A goatnet whose gate is green, the `goatbuilder` binary, an edge host, and a counterparty running their own goatnet |
| You finish with | One peering live: your goatnet reads the partner's released topics and the partner reads yours, each refused everything else, proven by a round trip |
| Prior | [Tutorial 2 — the first federated node](02-first-federated-node.md) |

A joiner (tutorial 2) is a second site of **your own** goatnet: it receives your
account by replication and you vouch for its identities. A federation boundary node is the
opposite act. The party on the far side owns their goatnet, their certificate
authority and their identities; you recognise them, you do not vouch for them,
and no account replicates across. The two goatnets stay separate and exchange
only what each deliberately releases.

The supported path is `goatbuilder federate`. The script it stands beside,
`ops/scripts/peering-standup.sh`, runs the same fourteen phases and stays
documented; each step below names it.

**One command runs the procedure.** At a terminal, `goatbuilder federate <partner>`
runs every phase. It runs `plan`, `deploy` and `test` in order, and each is
also a command of its own, with `status` to read where a peering stands. You
make one decision: the partner, and the release sets it receives.
`federation.toml` owns those sets, and the peering's declaration may only
narrow them. The run then asks you at the terminal, at three phases:

- phase 5: you type the verifying key the partner reads aloud, and confirm that
  they read their CA fingerprint;
- phase 6: you confirm that the agreement digest you both read is the same;
- phase 10: you approve the plan's hash, then what your core admits, including
  the reviewed configuration change, before your core router restarts.

Acceptance ends in result bundles both operators exchange by file and review.
Publishing `exchanging` afterwards is a third deliberate act by both operators,
through a reviewable change. The
[runbook's step 1](../operations/sovereign-federation-runbook.md#step-1--run-goatbuilder-federate-partner)
covers each stage.

Partners are onboarded with this same
tooling and the onboarding guide, never with a one-off script
([partner-onboarding.md](../design/partner-onboarding.md)).

## The words used here

- **sovereign** — a party that runs its own goatnet under its own authority: its
  own certificate authority, management plane and identity domain. You are one
  sovereign; the counterparty is another.
- **federation boundary node** — one dedicated router process per partner, run on an edge
  host, that terminates the peering. It is deny-by-default and trusts only that
  partner's trust bundle. It is never your core router with the partner's trust
  added: a second certificate authority in the core router would let it mint any
  name your own services use, which is an authorization grant, not recognition
  (F-424).
- **peering** — the agreement and the link between two sovereigns, named after
  the counterparty. Everything about it is symmetric: each side does the same
  four things to the other — a reachability tunnel, a trust-bundle exchange, an
  agreed certificate name, and one access rule scoped to the release prefix.
- **release namespace** — the keys a sovereign deliberately shares. Data crosses
  only under these; a partner writes only under `from/<their-own-code>/` and
  reads only your declared release prefixes, enforced by the edge router's
  access rule (cross-sovereign-federation.md §5.6).
- **grant encryption** — the per-reader control. A message meant for certain
  readers is sealed to them when it is published, so a copy forwarded or stored
  by mistake can be opened only by the readers it named
  ([ADR 1208](../adr/1208-sovereign-environments-release-namespaces-and-grant-encryption.md),
  grant-keyed-encryption.md). The router's
  access rules are static and never carry a read grant.
- **phase** — one numbered, re-runnable step of the peering. A failed phase is
  fixed and resumed by number; phases 5 and 10 are manual, the exchange and the
  review of what was rendered, and each stops the run on purpose.

## Recognition is not access

Holding a partner's trust bundle grants them nothing. Access is three steps, each
a separate, deliberate act, and each with its own control that holds a partner
there until the next act is taken (cross-sovereign-federation.md §4):

| Level | What the partner can do | What stops them going further |
|---|---|---|
| **Recognised** | Nothing. You hold their bundle; no link exists. | No tunnel is up, and a CI guard keeps their bundle off every core host. |
| **Connected** | Complete a TLS session to your edge router. | No access rule names their certificate, and the edge default is deny. |
| **Exchanging** | Write under `from/<their-code>/`, read your declared release prefixes. | One access rule naming their agreed certificate, scoped to that prefix and nothing else. |

`goatbuilder federate` walks a peering from recognised to exchanging. Each phase
is one of those deliberate acts, and the last phase proves the partner reached
exactly "exchanging" and no further.

## Rehearse it on the fixture

You cannot rehearse a whole peering on a laptop — the far side is another
sovereign's goatnet. What you rehearse is the **plan**: `federate --dry-run`
prints every phase and the exact command it will run, and touches nothing. Read
it before you have a counterparty, so the live run holds no surprises.

The worked example declares the peering for you. The fixture
`ops/goatbuilder/fixtures/goatnet-from-scratch/03-boundary-node` is the goatnet from
tutorial 2 with one `peerings:` entry added — `hello-ally`, on the `edge` class
at `alpha`. `--mock` points `federate` at that flat declaration (the same
`--mock` tutorials 1 and 2 use for `standup`), so the plan is the one your
declared peering produces. A peering you have not declared is refused before any
phase runs — the "declare it first" check.

The agreement that phase 6 composes decides the transport, and phase 11 reads
that choice. So the dry run can show the transport phase the way a real plan
does, place a one-line stand-in for the agreement first — a real run writes this
file itself in phase 6. The plan also names the inputs it finds on the laptop,
such as an age identity under your home directory; the last command points
`HOME` at an empty folder for this one run, so your plan is the recorded one.
The work folder has a fixed name for the same reason: the plan wraps long
lines, and a path of another length wraps them elsewhere.

```bash
WORK=/tmp/goat-peering-rehearsal
rm -rf "$WORK"; mkdir -p "$WORK"
printf '{"transport":{"kind":"ipsec-fips"}}' > "$WORK/agreement.json"
HOME="$(mktemp -d)" GOAT_BIN=goat goatbuilder -C . --mock ops/goatbuilder/fixtures/goatnet-from-scratch/03-boundary-node \
  federate hello-ally --as zagros --work "$WORK" --dry-run
```

**Checkpoint 1.** Your output matches
`ops/goatbuilder/fixtures/goatnet-from-scratch/checkpoints/03-boundary-node.txt` line for
line. The checkpoint is recorded with `goatbuilder` built from the same commit as this
page (`ops/tutorials/check.sh`, on every pull request that changes `goatbuilder`
or the tutorials), so use a checkout at your release's tag. Read it before moving on:

- The fourteen phases run in the staged-delivery order: a fail-closed preflight
  (1), the federation interface and the bundle prepared so they can be measured
  (2), your half of the package read from your running system (3) and linted (4),
  the exchange through the peering directory and the key read-back (5), one agreement composed from both packages with no
  perspective (6), verified from your side (7), the peering certificates minted
  from it (8), the access rules and configuration rendered (9, the only writer),
  the manual review that admits the edge on your core (10), the agreed transport
  opened (11), the edge router deployed (12), the SPIRE trust domains federated
  (13), and acceptance (14).
- Phases 5 and 10 are `MANUAL` in the plan. On a real run at a terminal the
  command asks in the run, at phases 5, 6 and 10. At phase 5 the packages are
  exchanged through the directory, you and the counterparty read your keys and
  CA fingerprints to each other, you type their key and confirm their
  fingerprint. At phase 6 you confirm the agreement digest. At phase 10 you
  approve the plan and then what your core admits. Without a terminal the run stops at
  each, and the stop names the command that carries on.
- Phase 11 opens the transport the **agreement** chose, read from the agreement
  itself. Here that is `ipsec-fips`, so it runs `peering-edge.yml`; `wireguard`
  runs `peering-wg.yml`. If the two
  parties' packages do not intersect on a transport this repository can stand
  up, phase 11 refuses rather than substituting the other one — a tunnel that
  does not match the agreement is exactly the drift the flow exists to prevent
  (F-495).
- `--as zagros` names which sovereign you are. It is stamped onto the compose,
  verify, mint and apply commands so every artifact records the party that made
  it; a real run reads it from the declaration when you omit the flag.

## Before the real run

Everything the driver cannot create for you. The canonical procedure behind it
is the sovereign-federation runbook
(`docs/operations/sovereign-federation-runbook.md`).

1. **A counterparty running their own goatnet**, and an agreement on what data
   flows each way. The peering's names, prefixes, transport and certificate names
   are derived from the two packages, never agreed by hand. Without the far side
   there is no peering to complete; this is why the tutorial stops at the plan on
   a laptop.
2. **An edge host**, a peer of your own goatnet's mesh in node class `PEERING-EDGE` (it reaches
   only your core router's fabric port and mesh DNS; ADR 1219). The boundary
   router runs here, not on a core host. Each peering has its own edge group
   (`--edge-group`, default `<peering>_edge`). A peering names its machines with
   `hosts: {edge: <address>, core: <address>, user: <user>}`; without `hosts:`,
   `goatbuilder federate allocate` takes them from your site inventory, which
   already names the edge with the core. `allocate` then writes the inventory
   that `plan` reads:
   - when every peering declares `hosts:`, one file for all of them,
     `ops/ansible/inventory/peering-edges.ini`;
   - otherwise one file for each peering with machines, from `hosts:` or the
     site inventory, `ops/ansible/inventory/peering-<edge group>.ini` (for
     example `peering-<peering>_edge.ini`), beside a hand-written
     `peering-edges.ini` if you keep one.

   goatcore ships none of these files, because the hosts are yours.
3. **The peering declared**: a row under `peerings:` in `goatbuilder.yaml` for
   this counterparty on this environment. The one you name must be declared, so
   a typo is refused before anything runs. Then
   `goatbuilder federate allocate <peering>` writes the files a person used to
   write: the peering's values, its inventory, both deployment halves and its
   `federation.toml`. Review and commit them. A peering that already runs by hand
   keeps its own files.
4. **A peering directory both sides reach** (saltlick), and your signing key and
   CA, declared once in `goatbuilder.yaml`. The run reads these declarations, so
   nothing is exported by hand. `FED_DIRECTORY_URL`, `SSL_CERT_FILE`,
   `FED_SIGNING_KEY`, `FED_CA_CERT` and `FED_CA_KEY` stay as overrides. A
   relative key path is read inside your goat context.

   ```yaml
   environments:
     - name: zagros
       # ...
       peering_directory:
         url: https://directory.example.org:8443
         ca_cert: directory-ca.pem      # only when its certificate is not a public one
   secrets:
     store: env-file
     federation:
       signing_key: federation/signing.key
       ca_cert: federation/ca.pem
       ca_key: federation/ca-key.pem
   ```

   Phase 5 uploads your package and CA, fetches theirs, and prints both
   verifying keys and CA fingerprints. You read yours to each other on one call,
   and type theirs back when the run asks. A key taken from the package it
   verifies proves nothing, and phase 6 refuses to compose for any party whose
   key is not bound.
5. **A FIPS-mode fabric image on both edge routers**, which belongs in the
   agreement: the data's cryptography is carried by the fabric TLS session, not
   by the tunnel (cross-sovereign-federation.md §5.1).
   A partner who does not run one gives a one-sided claim, which is a decision to
   record.
6. **What phase 1 runs on your laptop.** Phase 1
   (`ops/federation/standup/preflight.py`) changes nothing on any machine, but
   it runs four things from the laptop that drives the run:
   - `ansible-playbook --version`, because the later phases run their plays from
     this laptop; an ansible-core older than 2.19 is refused (GB-694).
   - `docker compose version`, with the laptop's own `docker` client, because
     phase 12 deploys the edge router with `docker compose`.
     `FED_SKIP_LOCAL_DOCKER_CHECK=1` turns this check off.
   - the laptop's `docker` client (`docker ps`, `docker inspect` and
     `docker exec … cat`) against the core's daemon at `FED_ROUTER_DOCKER_HOST`,
     which goatbuilder derives from the declaration, else at `DOCKER_HOST`; with
     neither set, the local runtime (Docker or Podman). These read the core
     router and its receive stores.
   - a read-only Ansible play, `peering-preflight.yml`, on the edge and core
     hosts, through `ops/scripts/with-aws`, which uses `aws-vault` when it is
     installed. `GOAT_AWS_MODE=profile` uses `AWS_PROFILE` instead, and
     `GOAT_AWS_MODE=none` runs the play with no AWS credentials at all.

   `FED_PREFLIGHT_NO_LIVE=1` skips the last two, the live reads; each is
   reported SKIP, not passed (`goatbuilder federate plan --no-live` sets it).
   With `FED_PREFLIGHT_STRICT=1` a SKIP refuses the run.

## Run it on your hardware

Your hardware is any machine you reach over the network: a physical board or a cloud host.

For a physical machine you also need a label printer with durable (laminated) tape: every network technician or administrator and every platform engineer or administrator carries one for site work. Name each machine in the inventory before power-on and label it at unboxing ([`bare-metal-install.md` section 5](../operations/bare-metal-install.md#5-standards-for-every-node-it-will-move), [ADR 1282](../adr/1282-machine-names-and-labels.md)), never later.

The same command, against your peering. `<peering>` is the counterparty's name;
`<ours>` is your sovereign code.

```text
goatbuilder federate <peering> --env <env> --as <ours> --dry-run
```

The plan is the command reference; there is no second list to drift. When it
reads right, run it for real at a terminal:

```text
ops/scripts/with-secrets \
  goatbuilder federate <peering> --env <env> --as <ours>
```

The run asks you at **phase 5**, after the directory step has uploaded your
package and CA and fetched theirs. If their entry is not there yet, run the
command again once they have run theirs; it resumes where it stopped. Read your
verifying key and CA fingerprint to each other on one call. The run shows their
CA fingerprint as the directory served it and asks whether they read the same
one: type `yes`. Then type their verifying key as they read it, 44 characters.

At **phase 6** the run shows the agreement digest. Read it to them and listen to
theirs, and type `yes` when the two are the same. If they have not reached
phase 6 yet, they have no digest to read: press Enter to stop, and run the
command again once they have. A run again does not ask for what you have
already confirmed.

At **phase 10** the run makes the plan, shows it and asks you to approve its
hash. Then it shows what your core will admit: the access fragment, the
certificates, every file it places and where, and how the core restarts. Only
you may change your own core, so it asks again before anything there changes:
type `yes` to approve it, or `pr` to write it to a file for a pull request
instead, as `--review-in-pr` does below. On a core deployed by the goat-zenoh role, admission takes the role's own
inventory group, `site_id`, play and org fragment from the role's declarations,
and needs no restart command. Then the run carries on through acceptance, which
passes only as "Done means proven, not deployed" below describes.

Without a terminal, run the stages yourself:

```text
goatbuilder federate plan <peering> --env <env>
goatbuilder federate deploy <peering> --env <env> --yes --approve-plan <hash> --review-in-pr
goatbuilder federate deploy <peering> --env <env> --yes --approve-plan <hash> --approve-admission <digest>
goatbuilder federate test <peering> --env <env> --yes
```

`--review-in-pr` writes what your core will admit to a file for a pull request
and stops; after the review, `--approve-admission` takes the digest it names.
Without either flag, `deploy` prints the same summary, writes it to the same
file and refuses (GB-630), naming the digest and the command that carries on.
`--no-confirm` keeps both confirmations by hand, as before: the run stops at 5
and 10 and resumes with `--from 6` and `--from 11`.

A phase that fails says which phase, what state the peering is in, and the resume
command. Every phase is idempotent: fix the cause, resume from that number. The
verb's exit codes are specific — 20 a composition refused, 21 a lint refused, 22
a diff refused, 23 a value that could not be derived.

**The scripts avenue.** The same run, unsupported but documented:
`ops/scripts/peering-standup.sh <peering> --plan`, then without `--plan`, and
`--from <phase>` to resume.

## Done means proven, not deployed

**Checkpoint 2.** Phase 14 is the acceptance gate, and it is the only check you
can make from your own side alone. It proves three things, in the words the gate
uses — **carries, refuses, and round-trips**:

- **Carries.** A sample you publish on your egress lane (`from/<ours>/**`)
  reaches the partner, and a sample they publish on theirs reaches you.
- **Refuses.** A write outside the agreed prefix is denied. Denial is silent on
  the fabric (F-177),
  so this is checked by live fire, never by reading the configuration.
- **Round-trips.** You emit a nonce under your wire name; a responder on the
  partner's goatnet answers under theirs; you match the nonce and the payload
  digest. It belongs last because it is the only stage that fails when an earlier
  one silently half-works — a peering can be established, mutually authenticated,
  and carrying nothing, with nothing logged at either end.

With a counterparty that runs its own side, run phase 14 as a bilateral
session: both sides run `goatbuilder federate test <partner> --bilateral <attempt>`
with the same attempt number, within `FED_SESSION_WAIT` of each other. Each side
then proves the rows whose surface it owns, and the partner's half arrives
signed in its result
([federation-acceptance.md](../design/federation-acceptance.md) §6.4). The
refusal rows need one more setting at each side: your own probe launcher, as
`FED_PROBE_LAUNCHER_OURS` (below). Without it, the partner's refusal rows stay
BLOCKED, name you, and the verdict is INCOMPLETE (exit 3). Your edge's log and
your SPIRE server are read from your declarations. This is built and tested in
the federation test environment; it has not yet run between two goatnets on
real machines.

When you run both sides yourself, each side can be given the other's surfaces,
and phase 14 can pass. The command derives only your own side. Give it the
partner's in the environment of the run, at each side:

- `FED_THEIRS_REST`: the partner core's REST surface;
- `FED_SSH_THEIRS`: ssh to the partner's core host, when that surface is bound
  to the core's loopback;
- `FED_SPIRE_THEIRS`: the command that runs the partner's `spire-server`;
- `FED_PROBE_LAUNCHER`: a launcher that starts, stops and checks the run's
  probe sessions, which hold the partner's identities. Its contract is
  [federation-acceptance.md](../design/federation-acceptance.md#24-run-owned-time-limited-probes)
  §2.4.

goatcore ships a launcher for a deployment's edge hosts,
`ops/federation/standup/probe-launcher.sh`; its header lists its settings
(`FED_PL_SSH` or `FED_PL_LOCAL`, `FED_PL_DIR` for the identities it installs,
`FED_PL_PINS` for its image). Given as `FED_PROBE_LAUNCHER` with the partner's
identities, it runs on the partner's edge host, which only a party running both
goatnets can do. Given as `FED_PROBE_LAUNCHER_OURS` with your own identities, it
runs on your edge host and dials the partner's, which is what each side of a
bilateral session gives. The two are refused together. Without a launcher, the
rows that need one are BLOCKED and phase 14 ends INCOMPLETE (exit 3).

The access decision itself is a reviewable record: one file per partner under
`ops/federation/partners/` in your goatnet's own repository, changed by pull
request and gated by `ops/federation/validate-partners.py`. goatcore ships one
file there, `EXAMPLE-hello-ally.yaml`, as the shape to copy; the fields are
explained in `ops/federation/README.md`. Adding the file grants nothing; access
follows only when the edge runs with it.

## Undo

To back out one peering and leave every other peering and your core as they
were, survey it first, then remove it:

```text
goatbuilder federate backout <peering> --env <env> --dry-run
goatbuilder federate backout <peering> --env <env>
```

The dry run prints every resource the back-out would remove, per host. The
real run asks you to confirm, then removes the peering's tunnel, SPIRE
federation, edge router, republisher, forwarder mapping and core admission.

Cutting a peering is local, immediate and unilateral — you do it on your own edge
host, and it severs established sessions. On the IPsec edge `goatbuilder federate`
builds, remove the partner's certificate-authority file, reload, and terminate
the session; dropping the authority file alone does not tear down a session
already up. The partner's authority file is the revocation instrument: because it
is one per peering, rotating it retires that partner's certificate exactly and
nothing else (cross-sovereign-federation.md §7).

## What you have now, and what is still ahead

One peering, carrying released data in both directions under the agreed prefixes
and nothing else. This tutorial is the light, in-builder rehearsal of the
`federate` flow; to run cross-environment federation end to end against released
artefacts — a second goatnet, real package exchange, a live acceptance gate —
the standalone repository `hello-galaxy-cross-env-federation` does the
same flow in full. The deeper material lives in the canon this tutorial wraps:
cross-sovereign-federation.md for the
trust model and the edge profile, [ADR 1157](../adr/1157-cross-sovereign-federation-edge-terminated.md)
for the one-forwarding-router-per-sovereign-root decision, and
[ADR 1208](../adr/1208-sovereign-environments-release-namespaces-and-grant-encryption.md)
for release namespaces and grant encryption.

**Status, so the plan holds no surprises.** The flow has run through this driver on two real hosts
across the internet, both sovereigns ours, 13 of 13 acceptance checks from each side
(M-125). It has not yet run between two goatnets or with a real counterparty. Grant encryption
across a federated boundary is tracked under F-481.
To run both sides of a peering yourself, follow [tutorial 4](04-two-sovereigns.md).
