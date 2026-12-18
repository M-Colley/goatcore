# Tutorial 1 — A new goatnet, from nothing

You will stand up a goatnet's first site, its **founder**: the management stack,
the router, the observability host if you have one, and the rescue node, in the
order the doctrine fixes, ending at an acceptance gate that says green. You
rehearse the whole run on a worked example first, in under a minute and on your
laptop; then you run the same verbs against your own hardware.

| | |
|---|---|
| Audience | A platform admin standing up a goatnet for the first time |
| Time | The rehearsal: ten minutes. The real run: a working day the first time; the target is one hour |
| You need | The `goatbuilder` binary and a checkout of the goat repository at the same release's tag (step 1), and for the real run the hardware and accounts in "Before the real run" |
| You finish with | A founder site whose acceptance gate is green and whose every component is proven from the hosts' own records |
| Next | [Tutorial 2 — the first federated node](02-first-federated-node.md) |

The supported path is `goatbuilder`. The script it stands beside,
`ops/scripts/goat-standup.sh`, runs the same phases and stays documented; each
step below names it.

## The words used here

- **goatnet** — one environment: its own mesh, identity, certificate authority and data fabric.
- **site** — one place's machines inside a goatnet. The first site is the **founder**: it originates the account, the certificate authority and the access policy. Every later site is a **joiner** (tutorial 2).
- **class** — what a machine is for: `core` (the management stack), `obs` (observability), `breakglass` (the rescue node).
- **phase** — one numbered, re-runnable step of the standup. A failed phase is fixed and resumed by number.
- **record** — the line each machine writes after it converges, naming exactly what it runs. "Done" means every record names what was declared, never that a play finished.

## 1. Get the binary

Use the newest `goatbuilder` release and a checkout at its tag,
`goatbuilder/v<version>`: a release reads this repository's files in the format
of its own release, and a `main` checkout newer than it can hold a file that
format does not know (GB-374). The first line finds the newest tag:

```text
TAG="$(git ls-remote --tags --sort=-v:refname https://github.com/usareur-af/goatcore.git 'goatbuilder/v*' | sed -n 's#.*refs/tags/\(goatbuilder/v[0-9]*\.[0-9]*\.[0-9]*\)$#\1#p' | head -1)"
git clone --branch "$TAG" https://github.com/usareur-af/goatcore.git && cd goatcore
```

Download the binary from that release, or from `get.<site>/goatbuilder/` inside
any goatnet that serves it, and verify it before you run it. Run these outside
the checkout, so its tree stays clean; `<os>-<arch>` is `linux-amd64`,
`linux-arm64` or `darwin-arm64`:

```text
REL="https://github.com/usareur-af/goatcore/releases/download/$TAG"
curl -fsSLO "$REL/goatbuilder-<os>-<arch>"
curl -fsSLO "$REL/SHA256SUMS"
curl -fsSLO "$REL/SHA256SUMS.cosign-bundle"
mkdir -p ~/.local/bin
COSIGN="https://github.com/sigstore/cosign/releases/download/v3.1.6"
curl -fsSLO "$COSIGN/cosign-<os>-<arch>"
curl -fsSL "$COSIGN/cosign_checksums.txt" | grep " cosign-<os>-<arch>$" | shasum -a 256 -c
install -m 0755 cosign-<os>-<arch> ~/.local/bin/cosign
export PATH="$HOME/.local/bin:$PATH"
cosign verify-blob --bundle SHA256SUMS.cosign-bundle \
  --certificate-identity-regexp '^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goatbuilder/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
shasum -a 256 -c --ignore-missing SHA256SUMS
install -m 0755 goatbuilder-<os>-<arch> ~/.local/bin/goatbuilder
goatbuilder --version
```

`goatbuilder --version` prints the version in the tag. `cosign` is Sigstore's
verifier, a single binary from its releases page,
https://github.com/sigstore/cosign/releases; the lines above take v3.1.6 and
check it against that release's checksums. `~/.local/bin` must be on your `PATH`:
the `export` line does it for this terminal; Ubuntu adds it at the next login
once the directory exists, and on macOS tutorial 0's `~/.zprofile` line does. It is the check on a first
install. Once a verified goatbuilder is installed, it checks each newer release
you download into a directory, without cosign:
`goatbuilder update verify-release <dir> --signer USAREUR-AF/goatcore --version <version>`.
From source
instead, in any checkout: `cd crates && cargo build --release --locked -p goatbuilder`.

Install the `goat` client too: phase 12's acceptance probe and the assay's goat
CLI rows run it on this machine. Take the release the checkout serves to the
goatnet's users. Run this from the root of the checkout; the download goes to a
temporary directory and the binary to `~/.local/bin`, both outside the checkout.
`cosign` checks the signature of the release's `SHA256SUMS` before the binary is
installed, as above; the signer is the same release workflow, on a `goat-cli-v`
tag:

```text
GOAT_TAG="$(sed -n 's/^goat_get_release_tag: "\(.*\)"$/\1/p' ops/ansible/roles/goat-get/defaults/main.yml)"
GOAT_REL="https://github.com/usareur-af/goatcore/releases/download/$GOAT_TAG"
(cd "$(mktemp -d)" && curl -fsSLO "$GOAT_REL/goat-<os>-<arch>" \
  && curl -fsSLO "$GOAT_REL/SHA256SUMS" && curl -fsSLO "$GOAT_REL/SHA256SUMS.cosign-bundle" \
  && cosign verify-blob --bundle SHA256SUMS.cosign-bundle \
       --certificate-identity-regexp '^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goat-cli-v' \
       --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS \
  && shasum -a 256 -c --ignore-missing SHA256SUMS \
  && mkdir -p ~/.local/bin && install -m 0755 goat-<os>-<arch> ~/.local/bin/goat)
goat --version
```

## 2. Rehearse it on the fixture

The worked example is a goatnet called `zagros` with one founder site, `alpha`:
two core machines, one observability machine, one rescue node, five components.
A scripted converger stands in for the hosts, so every verb runs for real
against files, nothing touches a network, and the output is the same every
time. One core machine converges only on its second look, so you see the verb
keep watching a class until every record agrees.

The commands below run from the root of this repository. The worked example is
also a repository of its own, `USAREUR-AF/hello-galaxy-goatenv`:
from a clone of it, use `01-founder` in place of
`ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder`, or run `./run`, which does
both tutorials' rehearsals and the checkpoint comparison.

```bash
WORK="$(mktemp -d)/zagros"
cp -R ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder "$WORK"
goatbuilder standup zagros --site alpha --mock "$WORK" --ack "A Platform Admin" --yes
goatbuilder status --env zagros --mock "$WORK"
goatbuilder assay zagros --values ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder/assay-values.yaml --plan
```

**Checkpoint 1.** Your output matches
`ops/goatbuilder/fixtures/goatnet-from-scratch/checkpoints/01-new-goatnet.txt` line for
line, apart from the milliseconds. Read it before moving on:

- The phases run in the doctrine's order: 5 the management stack, 9 the router
  and the observability stack, 12 the service surface, 14 the rescue node.
- Every component is **published** first with a serial number (1 to 5), then
  observed on each machine of its class until that machine's record names it.
- The last line of `standup` says `declared → verified: 5 components on 4
  machines … every record names its declared ref`. That sentence is the
  definition of done; on hardware it carries the time the one-hour target is
  measured against.
- `status` reads declared against recorded per machine and finds nothing pending.
- `assay --plan` lists, by layer, every acceptance check that applies to a
  founder site with an observability machine and a rescue node, and the ones
  that read N/A (the federation rows wait for tutorial 2). On hardware the same
  verb without `--plan` runs them; that is checkpoint 2.

Run it twice. The second run publishes again and every machine is already
converged: re-running a standup is always safe.

## 3. Before the real run

Everything the driver cannot create for you, in one list. The canonical
procedure behind it is the standup runbook (`docs/operations/goatnet-standup.md`).

1. **Hardware.** The host-site baseline is four nodes (a core pair and an
   observability pair); one core host is enough to start. Each runs the fleet OS
   with disk encryption. One core host is a whole first site: the observability
   host is optional, and a site without one declares `has_obs_host: false` in
   its `vars.yml`, as the example below does. Adding one later is row 6 of the
   runbook's [prerequisites](../operations/goatnet-standup.md#before-phase-1--what-the-driver-assumes-already-exists)
   and [the obs leg](../operations/goatnet-standup.md#the-obs-leg--built-in-parallel);
   it needs a Forgejo that you run for the goatnet, as goatcore ships no Forgejo
   role.
2. **The site's declaration.** Start from the example site in
   `ops/ansible/group_vars/_examples/zagros_hosts/`, one core host on a LAN for
   the synthetic goatnet `zagros`, written from this release by
   `ops/scripts/example-site.py`. For a site `meadow`:

   ```bash
   python3 ops/scripts/standup-config-preflight.py meadow_hosts --scaffold meadow \
       --scaffold-from _examples/zagros_hosts
   ```

   writes `group_vars/meadow_hosts/` with the name re-threaded, each secret
   kept as a lookup of an environment variable under the site's prefix
   (`MEADOW_` for the example's `ZAGROS_`), and every other decision (the
   host's address, image pins) marked `TBD_`, and prints
   the absent block for the pins (item 3). If you already run a goatnet, pass its
   group instead. The scaffold ends `NOTHING HERE IS DEPLOYABLE YET` with exit
   status 1: that is its result when it worked. Work through every `TBD_`: the
   preflight fails while one remains. A site owes these files, and the example holds a starting point for
   each:

   | File | From the example |
   |---|---|
   | `ops/ansible/group_vars/<site>_hosts/*.yml` | the scaffold above |
   | each pinned component the site does not run, declared absent under its `deviations:` in `ops/pins/fleet-pins.yaml` | `absent-components.yaml` (the scaffold prints the block) |
   | `ops/ansible/inventory/mgmt-hosts.ini` | `site-files/mgmt-hosts.ini.example` |
   | `ops/ansible/inventory/doors.yaml` | `site-files/doors.yaml.example` |
   | `ops/dns/<site>/<site>.lan.hosts` | `site-files/lan.hosts.example` |
   | `ops/enrollment/manifests/<site>-certs.yaml` | `site-files/certs.yaml.example` |
   | `ops/goatnets/cross-env.yaml` | `site-files/cross-env.yaml.example` |
   | `ops/validation/goatnet-runners.yaml` | `site-files/goatnet-runners.yaml.example` |
   | the goatnet's ACL rules and assertions in `ops/warrant/rule-intents/netbird-acl.yaml` | `netbird-acl.example.yaml` |
   | its ACL groups in `ops/ansible/netbird_acl_taxonomy.yml` | `netbird-acl-taxonomy.example.yaml` |

   The site-files entries are copied by hand: replace `zagros` and the
   documentation address `192.0.2.10` with your site's name and address. With
   `assay_probe_enabled: true` (the example's value), phase 1 refuses the site
   until `zenoh_universal_read_cns` lists `goat-assay-probe-trial-peer` and the
   goatnet has `netbird_acl_tests`; both come from the example. Once the ACL
   rules are in place, `python3 ops/warrant/generate.py` writes
   `ops/ansible/netbird_acl_matrix.yml` from them; phase 1's ACL gate reads that
   file.

   The example encrypts a data disk at `/dev/nvme0n1` (check the device with
   `lsblk`: phase 2 formats it). A host with no second disk, or a VM, runs
   unencrypted at rest, the one exception the runbook's decision 1 allows. Its
   `vars.yml` then reads:

   ```text
   docker_engine_data_root: "/var/lib/docker"
   docker_engine_containerd_root: "/var/lib/containerd"
   require_docker_data_separate_mount: false
   luks_volumes_mgmt_host: []
   ```

   and the choice is recorded under `exclusions:` in
   `ops/ansible/group_vars/.groupvars-parity.yaml`:

   ```text
   exclusions:
     meadow_hosts:
       __group_class__: "one core host with no second disk: unencrypted at rest (goatnet-standup.md decision 1)"
   ```
3. **The goatnet's entries.** The goatnet's row in `ops/pins/fleet-pins.yaml`,
   its rung in `ops/release/ladder.yaml`, and its door in
   `ops/ansible/inventory/doors.yaml` if your laptop will not sit on its mesh.
   `ops/goatbuilder/goatbuilder.yaml` is generated from the first two by
   `python3 ops/goatbuilder/gen-config.py` (it needs PyYAML). It needs both:
   a row under `goatnets:` in the pins that names the goatnet's inventory
   groups, and a rung with `status: live` in the ladder. For a goatnet `zagros`
   whose one site's group is `zagros_hosts`:

   ```text
   goatnets:
     zagros:
       members: [zagros_hosts]
   ```

   in `ops/pins/fleet-pins.yaml`, and

   ```text
   rungs:
     - {name: zagros, goatnet: zagros, status: live}
   ```

   in `ops/release/ladder.yaml`. Without the rung the generator stops with
   `ladder.yaml has no live rungs`. The goatnet's signed intent names its CA
   by the `goat_ca_id` its sites' group_vars set (item 6); a row whose CA id
   lives under another key names that key with `ca_id_var:`. Then `goatbuilder validate` checks the
   generated file, and `python3 ops/pins/generate-pins.py` writes the site's
   `pins.yml`. A component of the fleet that this site does not run is declared
   absent for the goatnet, or the generator stops naming it
   (`<component>: '<site>_hosts' (goatnet '<env>') carries no deviation`). Item 2's
   scaffold prints the block; under each such component in
   `ops/pins/fleet-pins.yaml` it reads:

   ```text
   deviations:
     zagros: {absent: true, reason: "not run at this site"}
   ```

   Each run also prints that the goatnet's intent signature is STALE. The
   standup's push deploy does not read the signed intent, so a first standup
   goes ahead without it. The example site of item 2 is the complete declaration
   of `zagros` at this release.
4. **Secrets.** A team with a password store keeps the variables the plays
   template there; the laptop holds references only, one `op://` line each, in
   `.envrc.local.d/<file>.refs`. `goatbuilder doctor` names every one it needs.
   With no team store, keep them in a local env file. The checkout's
   `ops/goatbuilder/posture.yml` declares the team's store: delete it, generate
   the config again, and make the file; with no AWS account, every later
   command runs with `GOAT_AWS_MODE=none`:

   ```text
   rm ops/goatbuilder/posture.yml
   python3 ops/goatbuilder/gen-config.py
   goatbuilder secrets init --env <env>
   export GOAT_AWS_MODE=none
   ```

   The generated config then declares `store: env-file`. `secrets init` writes
   random values and lists by name the few it cannot make
   ([Secrets](../reference/goatbuilder/04-secrets.md)).
5. **Tools.** `goatbuilder doctor` checks them; the runbook lists the rest
   (`yq`, `sshpass`, `go`, `age`, `aws-vault`). On Ubuntu 24.04, tutorial 0
   installs them: [On Ubuntu 24.04](00-goatlite.md#on-ubuntu-2404) and
   [Set up Python, Ansible and the browser](00-goatlite.md#set-up-python-ansible-and-the-browser).
   With the release binaries, skip its `rustup` step, which builds goatbuilder
   and goat from source. Keep `go`: `mint-site-certs.sh` and phase 1 build the
   programs in `ops/enrollment` themselves. `sshpass` is needed only for a host
   that has a factory password and not your SSH key (phase 2's `seed-ssh-key.sh`
   uses it once), and `aws-vault` only with an AWS account; with
   `GOAT_AWS_MODE=none` it is not used.
6. **The goatnet's CA.** A new goatnet creates its own certificate authority.
   The site's cert manifest, `ops/enrollment/manifests/<founder-site>-certs.yaml`,
   is the one item 2 copied from the example. Its `ca.ca_id` names the CA, and
   `goat_ca_id` in `ops/ansible/group_vars/<founder-site>_hosts/vars.yml` must
   name the same CA: phase 12 signs the portal's certificate under it. Set both
   to the same id for this goatnet (for example `dev-meadow-ca-ecdsa-2026-12-07`),
   then create the CA:

   ```text
   ops/scripts/mint-site-certs.sh <founder-site> --mint-ca-only
   ```

   It writes the root certificate at the manifest's `ca.root_cert` and the root key,
   encrypted to your age identity (`~/.config/age/keys.txt`, created if absent), at
   `ca.root_key`. Back that identity up: it is the only way to decrypt the CA key.
   When the two ids differ, `goatbuilder standup`, its dry run included, stops
   before phase 1 and names both ([GB-617](../reference/errors/GB-617.md)).
7. **The values only you have.** Phase 1 refuses the run without `OWNER_EMAIL`, the
   first administrator's email address, and `PLATFORM_ADMIN_SSH_PUBKEYS`, the SSH
   public key of each person who will SSH into the hosts, one per line.
   `goatbuilder secrets init` lists both as `OPERATOR` values and fills the second
   from your own SSH public key when `~/.ssh` holds exactly one.

## 4. Run it on your hardware

For a physical machine you also need a label printer with durable (laminated) tape: every network technician or administrator and every platform engineer or administrator carries one for site work. Name each machine in the inventory before power-on and label it at unboxing ([`bare-metal-install.md` section 5](../operations/bare-metal-install.md#5-standards-for-every-node-it-will-move), [ADR 1282](../adr/1282-machine-names-and-labels.md)), never later.

The same verbs, against your site. `<env>` is the goatnet's key in the pins;
`<founder-site>` is the site id.

```text
goatbuilder validate
goatbuilder doctor --env <env> --credentials
goatbuilder standup <env> --site <founder-site> --dry-run
```

`--dry-run` prints every phase and the exact command it will run, and touches
nothing. It starts with the run's graph: every step, and which run side by side.
A real run takes `--mode max-speed` (the default: the observability host and the
image pull beside the phases, phase 12 in waves) or `--mode sequential` (one step
at a time, easiest to follow). That printout is the command reference; there is no second list to
drift.

Phase 11 reaches the goatnet's management service from this laptop by name, on a
LAN site as on an internet-facing one, so the laptop must resolve the goatnet's
names before the run. Service names have the form `<service>.<site>.<zone>`, and
the management service is `netbird.<zone>`. Until the mesh resolves them, one
line in the laptop's hosts file does, with the core host's address:

```text
echo '<core-host-address> netbird.<zone> dashboard.<site>.<zone> auth.<site>.<zone> oauth2.<site>.<zone> portal.<site>.<zone> mgmt.<site>.<zone>' | sudo tee -a /etc/hosts
```

Phase 13's assay reads the goatnet over TLS from this laptop, so the laptop
must also trust the goatnet's root certificate: the file the founder site's cert
manifest names as `ca.root_cert`, `ops/enrollment/ca/<founder-site>/root-cert.pem`
when the manifest was written from the template. When it reads right, run to phase 12:

```text
ops/scripts/with-secrets \
  goatbuilder standup <env> --site <founder-site> --ack "<your name>" --yes --to 12
```

then trust the root (on Ubuntu; tutorial 0's section 6 has macOS and Fedora)
and run the rest:

```text
sudo cp ops/enrollment/ca/<founder-site>/root-cert.pem /usr/local/share/ca-certificates/<founder-site>-root.crt
sudo update-ca-certificates
ops/scripts/with-secrets \
  goatbuilder standup <env> --site <founder-site> --ack "<your name>" --yes --from 13
```

`with-secrets` supplies the secrets from whichever store `goatbuilder.yaml`
declares (`secrets: store:`): 1Password or OpenBao references, sops,
git-crypt, a gitignored env file, or variables already exported. With no store
set up yet, `goatbuilder secrets init --env <env>` writes a local env file of
generated values, names the few that only an outside service can issue, and
names the values only you can supply (ADR 1204).

A run of an hour or more depends on the store answering throughout. Before
phase 1 the run checks that the store takes both a read and a write. A store
with a session, such as 1Password's desktop app, can still lapse later: then
phase 12 says so before it mints a service token. Without `--yes` it waits for
you to restore the store; with `--yes` it stops with GB-453, and you resume
from phase 12 once the store answers. [Secrets, a long run](../reference/goatbuilder/04-secrets.md#a-long-run-sessions-write-access-and-time)
says what each store needs.

Two phases wait for you and print exactly what to do: **8**, enrolling the
host into its own mesh, and **11**, the first browser login on an
internet-facing site. Do the step, then resume at the next phase (here, after
phase 8):

```text
goatbuilder standup <env> --site <founder-site> --from 9 --ack "<your name>" --yes
```

The run first prints the path of its log, then two lines per phase: its heading
and `ok in <time>`. A phase that runs past 30 seconds also shows how long it has
run against its usual time, and the task Ansible is on. That is the default
output level. Add `-q` for failures
only, `-v` to see the full output of Ansible and the scripts, or `-vv` to see
every command as well; the log always holds everything
([chapter 10 of the goatbuilder book](../reference/goatbuilder/10-sites.md#what-a-run-shows)).

A phase that fails says which phase, why, the fix and the log at every level;
the result then names what state the site is in and the resume command. Every
phase is idempotent: fix the cause, resume from that number.

**The scripts avenue.** The same run, unsupported but documented:
`ops/scripts/goat-standup.sh <founder-site> --plan`, then without `--plan`, and
`--from <phase>` to resume.

## 5. Done means green, proven

**Checkpoint 2.** Phase 13 runs the acceptance assay against values generated
from this goatnet's own configuration, and you can run it again at any time:

```text
goatbuilder assay <founder-site>
goatbuilder assay <founder-site> --var goat_via=<user>@<host>   # where your goat context lives
```

It checks the goatnet layer by layer: the hosts, the management stack, TLS and
DNS, the mesh, identity, the fabric, time, the service surface, the deploy
ledgers, the rescue node. The goat CLI rows read it as an operator would:
`goat status`, a `goat hello` round trip, `goat health` for every domain, `goat
who`. Every applicable row is `PASS`, and the table at the end shows the count
per layer. A row that could not run is `UNKNOWN`, which is never a pass; the
command exits 3 until there are none (GB-048). A goat CLI row needs a goat
context with this goatnet's fabric identity on the machine that runs it. Then:

```text
goatbuilder status --env <env>
```

Every machine of every class names its declared ref. **Checkpoint 3.** The last
phase redeploys the cross-goatnet surfaces; open another goatnet's overview and
find the new goatnet's card there before you call it done. Your first goatnet
has no other goatnet to show it: checkpoint 3 applies from the second goatnet,
after [tutorial 2](02-first-federated-node.md).

## Undo

Re-running is the repair: fix the cause and resume from the failed phase.
Retiring a goatnet runs the last phase in reverse: remove it from every roster
in one change, merge it, redeploy every cross-goatnet surface, then destroy its
infrastructure. Merging the removal alone changes nothing live.

## What you have now

A goatnet with one site that originates everything. Tutorial 2 attaches a
second site to it, the first federated node.
