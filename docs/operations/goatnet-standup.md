# GOAT-Net standup — the procedure. Start here.

If a site node cannot install, boot, connect, or converge, start with the
symptom router in [`site-node-troubleshooting.md`](site-node-troubleshooting.md)
before selecting a recovery procedure.

How to stand up a complete GOAT-Net from nothing to an acceptance-gate pass. A
**GOAT-Net** is one self-contained environment: a core management host running
the mesh control plane (NetBird management + signal + Postgres + Traefik), an
identity stack (Ory Kratos + Hydra), a Zenoh data-fabric router, and the
services on top — **plus, when the site declares one, a separate observability
host** (the ADR 0826 "Orin-C": Prometheus + Alertmanager + Grafana, and Forgejo,
the pub/sub state-of-record primary). The obs host is part of this path: the
driver builds it **in parallel** with the core host, automatically, whenever it
is identified and prepped (see [The obs leg](#the-obs-leg--built-in-parallel)).
What is still out of scope is a core A/B *pair* (vega / zagros-prod streaming
standby), which follows its own `<env>-bootstrap.yml` and runbook.

**New to this? Read [`goatnet-buildout-overview.md`](goatnet-buildout-overview.md)
first** — the big picture, the six-computer host node, and what to expect on time.
This doc is the step-by-step.

> ⚠️ **NOT YET CERTIFIED TURNKEY.** The driver's phase commands are transcribed
> from validated runs, but the whole path has **not** passed the cold-read drill
> — a non-author, no AI, this doc set only, standing a GOAT-Net up start to end
> with zero improvisation, which is the definition of done in
> `standup-remediation-plan.md`. The
> internet-profile chaining in particular (the phase 5 → 6 hand-off around Ory
> and the post-login re-runs) has not been driven end to end. **Expect gaps, and
> treat any step that needs improvisation or outside knowledge as a defect in
> the procedure, not operator error** — file it (see [When you hit a
> gap](#troubleshooting--when-you-hit-a-gap)). Do not present this as certified turnkey until the
> drill has passed. Where a default here suits a VM but not your host, the host
> wins — see [The decisions that must be right](#the-decisions-that-must-be-right).

---

## How this works — three engines and one driver

This procedure is not a transcript you hand-execute. It is three fail-closed
engines, chained by one driver. Read this doc once for the map and the
decisions; then the driver is your working surface.

| Engine | Answers | Command |
|---|---|---|
| **READY** | is the config surface complete and internally consistent, before any host is touched | `standup-config-preflight.py <group>` |
| **ORDER** | what runs, in what order, pausing at the genuinely manual steps | `goatbuilder standup <env> --site <site>` (supported); `goat-standup.sh <site>` the documented alternative ([ADR 1201](../adr/1201-two-avenues-scripts-documented-cli-supported.md)) |
| **DONE** | is every provisioned aspect actually live and *functional* (not just process-up) | `goatbuilder assay <site>` (= `run-acceptance.py --env <site> --all-eligible --by-layer`); re-run it any time after standup |

The ORDER engine has two avenues, and ADR 1201 keeps both working. Each **is**
the phase list below, executable: it runs each phase's tool/playbook in the
load-bearing order, runs the config gate before touching a host and the
acceptance gate after, and stops at operator-fired steps with the exact
instruction (resume with `--from <next>`). The supported avenue is `goatbuilder
standup <env> --site <site>`; `goat-standup.sh <site>` is the documented
alternative, kept functional and exercised by the same gates, and a script is
never removed because its verb exists. Both read the same config surface and run
the same numbered phases. Everything else in the repo is
*why* — start with
[`goatnet-deployment-doctrine.md`](../design/goatnet-deployment-doctrine.md), and
read it before changing anything here or in the deployment surface.

**When you hit a gap** — and you will until the drill passes clean — the fourth
engine is the feedback loop: file the gap against the remediation plan, and if it
is a wrong default, a missing config file, a coupled fact, or a silent failure,
add a check to the preflight or a row to the acceptance suite so the *next*
standup cannot hit it. That loop, not prose, is how this becomes turnkey.

---

## Pick your topology

**Pick the topology that matches what you are building — not the smallest one.**
The GOAT-Net deployments this fleet actually runs are
**internet-enrollable**: peers join over the public internet through cloud
relays and a public DNS zone, and the management host enrolls onto its own mesh
(phase 8). That distributed path — relays, public DNS, ACME, mesh-enrollment —
is the real system and the bulk of the work. LAN-only is a genuinely different,
smaller topology, not a warm-up for it.

One procedure covers all three; they differ only in **who owns the cloud
accounts** and **whether peers enroll over a LAN or the public internet** — not
in the phase order. The driver takes `--profile`; the AWS account is
`GOAT_AWS_PROFILE`.

| Topology | Peers reach the mesh over | Cloud accounts | `--profile` | `GOAT_AWS_PROFILE` |
|---|---|---|---|---|
| **Internet, usareur-af-hosted** | the public internet, via usareur-af's relays + DNS zone | usareur-af AWS + Cloudflare | `internet` | `usareur-af` (default) |
| **Internet, sovereign-owned** | the public internet, via **your** relays + zone | your own AWS + Cloudflare + domain | `internet` | your own profile |
| **LAN-only** | one LAN (or one laptop, as a VM) | none | `lan` | any profile `aws-vault` can resolve for GHCR pulls |

**A learner's first goatnet is goatlite**: `preset: lite`, one box, the LAN
profile, from [`docs/tutorials/00-goatlite.md`](../tutorials/00-goatlite.md).
The learner writes four facts and the preset derives the config surface this
runbook otherwise has you author by hand; the same fourteen phases then run. It is
an instance of this procedure, not a second one
([goatlite.md](../design/goatlite.md), [ADR 1213](../adr/1213-goatlite-preset-one-box-one-file.md)).

Choose **LAN-only** when the deployment really is LAN-scoped, or to exercise the
management stack in isolation — **not** as an on-ramp to an internet site.
Growing a LAN GOAT-Net into an internet one is not free: it means adding the relay
tier, the public DNS zone, ACME, and host mesh-enrollment (the relay-connect step of phase 5, and phases 7 and 8), none
of which the LAN path stands up. If the thing you are ultimately building is
internet-enrollable, build it that way from the start. The driver auto-detects
the profile from the config (`dashboard_cert_delivery_mode: acme` means
internet); pass `--profile` to override.

The internet topologies additionally need a **relay tier** (Terraform +
`goat-relay-colocated.yml`) and a **public DNS zone** stood up before phase 5: the
procedure is [Relay tier](#relay-tier) below. The sovereign case points its
Terraform tree and Cloudflare token at its own accounts.

---

## Before phase 1 — what the driver assumes already exists

> **From an unboxed machine?** The steps below assume Ubuntu 24.04 + full-disk
> LUKS + your key are already on the box. Getting there from bare metal —
> firmware settings, the installer USB, and the autoinstall answer file — is
> [bare-metal-install.md](bare-metal-install.md).

Both drivers (`goatbuilder standup` and `goat-standup.sh`) start at host
baseline. Everything here is **prior** to that, is not automated, and is the
single biggest gap between "I have hardware" and "I can run phase 1." Nothing
here touches a host; it is all repo, cloud and hardware.

| Prep | Before the run | What it is | Where |
|---|---|---|---|
| 1 | Hardware re-baseline | Boxes coming off another GOAT-Net: de-enroll from the old mesh, drop Spock/pgBackRest membership before wiping, revoke wg-cp0 bundles + leaf certs, `cryptsetup luksErase`, re-flash. Re-flashing an Orin needs an **x86 Ubuntu host cabled over USB-C** — a Mac cannot do it | `zagros-prod-standup-runbook.md` §"Orin decommission and re-baseline" |
| 2 | Credentials | Per-zone Cloudflare token (`Zone:Read` + `DNS:Edit`), GHCR `read:packages` PAT, AWS via `aws-vault add`, and the goatnet's CA: a new goatnet creates its own (`ops/scripts/mint-site-certs.sh <site> --mint-ca-only`); a site joining an existing goatnet gets the age-encrypted CA key from that goatnet's CA holder | [`.envrc.example`](../../.envrc.example) |
| 3 | Terraform tree (internet only) | `terraform-<env>/` with the cross-account fuse in the same commit; the zone, relays and DNS records live here. **The driver has no terraform phase.** Generating this tree for a full goatnet is not built: copy an existing `terraform-<goatnet>/` tree and rename it. A goatlite with `lite.internet` gets `terraform-<name>/main.tf` from `goatlite-render.py` | [goatbuilder-hardware-measurement.md](../design/goatbuilder-hardware-measurement.md#the-cloud-tree); `ops/ci/check-env-coverage.sh` checks the fuse |
| 4 | Zone reputation (internet only) | The moment the public zone exists, verify it in Google Search Console (add the verification `TXT` record alongside the zone's other records in `terraform-<env>/`) and submit a review request for the enrollment apex + `dashboard`/`auth`. A fresh public login domain is flagged as social engineering by default; establishing the zone with Google ahead of first enrollment is what keeps the red interstitial from ever appearing. The finish gate's `public-auth-fqdns-not-flagged` row is the backstop, not the fix | Search Console; finish-gate row in [Verification](#verification--done-means-green-proven) |
| 5 | Inventory + config surface | An inventory group `[<site>_hosts]` **and** the group_vars *file inventory* — ~30 files, not one `vars.yml` | `standup-config-preflight.py <group> --scaffold-plan` |
| 6 | Obs host (optional) | If the site has an observability host: `has_obs_host: true` in `group_vars/<site>_hosts/vars.yml`, its own config surface `group_vars/<site>_obs_hosts/` (`luks_volumes_mgmt_host` + `docker_engine_data_root` at minimum; `obs_scrape_targets` once the core host's address exists; `forgejo.yml`; at a site that joins a goatnet, where `join-node --class obs` enrols and builds it, also the site's facts its plays read, since the obs group is deliberately not a child of the site's group and inherits none of them: `netbird_version`, `mesh_enrollment_url`, `site_enrollment_dns`, `join_founder_site`, `site_id`, `site_dns_zone`, and `luks_passphrase_envvar`, which the LUKS play otherwise builds from a management host's `router_role`; each refused before any phase when missing, GB-454), an inventory group `[<site>_obs_hosts]` with the host (LAN address in `mgmt-hosts.ini`, mesh address in `mgmt-hosts-mesh.ini` once enrolled; `ansible_user` in `[<site>_obs_hosts:vars]`), and a `doors.yaml` row with `gv_group: <site>_obs_hosts`. All four present = the driver builds it in parallel; any absent = skipped with the reason, never an error | `standup-config-preflight.py <site>_hosts --obs <site>_obs_hosts` |
| 7 | Cert manifest | `ops/enrollment/manifests/<site>-certs.yaml`, from [`TEMPLATE-certs.yaml`](../../ops/enrollment/manifests/TEMPLATE-certs.yaml). Copy the template, never another GOAT-Net's manifest — its URI SANs name that GOAT-Net | template header |
| 8 | Fleet-pins row + parity | The env must appear in `ops/pins/fleet-pins.yaml` and the parity surfaces from the first commit, or it deploys unobserved | runbook §"Fleet-pins row" and §"Parity observability" |
| 9 | Env-door registry entry | One entry in [`ops/ansible/inventory/doors.yaml`](../../ops/ansible/inventory/doors.yaml) declaring the goatnet's door transport (`ssm` peer + port, or `tailscale` IP) so it is deployable off-profile. Phase 1 then renders its `doors.ini` / `doors-groupvars.ini` rows from it (`generate-door-inventory.py <site>`); without the entry the standup stops and names the fields. [env-doors](../design/env-doors.md) | `doors.yaml` + [`env-doors`](../design/env-doors.md) |
| 10 | Resource tagging | Tag the cloud resources the way your organisation's policy requires, with the AWS provider's `default_tags` in your terraform root module; `host-node`, `mesh-dns-host` and `relay-health-host` also take a `tags` variable that is merged with them. goatcore ships no compliance registry of its own. A LAN site with no cloud footprint has nothing to tag | your terraform root module |

**A goatlite skips this table.** Under `preset: lite` ([`goatlite.md`](../design/goatlite.md)), the first phase-1 gate runs `ops/scripts/goatlite-render.py`, which writes rows 5, 7, 8 and 9 (the config surface, the cert manifest, the pins row in the sidecar table `ops/pins/lite-pins.yaml`, the `direct` door entry) from the four facts in `goatlite.yaml`, and mints the goatnet's CA (row 2's one non-self-served item) on the first run.

`--scaffold-plan` is the one to run first, because it works before anything
exists:

```
ops/scripts/standup-config-preflight.py <site>_hosts --scaffold-plan
```

It lists every config file the reference env has, marks each `have` / `MISSING`
/ `excluded`, and treats a missing file as a decision you owe — port it
re-threaded for your site, or declare the absence with a reason in
`.groupvars-parity.yaml`. The reference environment is the file inventory to diff
against: `reference:` in `.groupvars-parity.yaml` names the group_vars directory
of a goatnet you already run. A fresh checkout declares none, and `--scaffold-plan`
refuses with that message until you set it or pass `--scaffold-from <group>`.
The count grows as service surfaces are added, so read the tool's number, not a
number written here.

`--scaffold <site_id>` then writes those files from the reference env. Any value
naming another environment is replaced with a `TBD_` sentinel. That covers list
items and indented values as well as top-level keys, and the preflight refuses
to pass while a sentinel remains. The preflight also refuses any config line
naming another goatnet's domain, unless the line carries an inline
`# cross-goatnet: <reason>`. CI runs the same check over every goatnet
(`ops/ci/check-no-foreign-goatnet-config.py`). The scaffold checks list items
and indented values as well as top-level keys, because a nested list naming
another goatnet's relays passes a top-level-only check and every one of them answers.

From a real goatnet's group, the scaffold also refuses to copy what is true only
of the reference's own machines. Their mesh addresses (`mesh_ip_a`, `mesh_ip_b`)
and router identities (any key ending `_zid`) become `TBD_`, and so does the
reference's hardware and size: `luks_volumes_*`, `docker_engine_data_root`,
`docker_engine_containerd_root`, `require_docker_data_separate_mount`,
`intra_site_pair` and `site_deploy_tier_max`, each marked "set from this site's
own hardware". A key ending `_site` is set to the new site, except
`join_founder_site` and `goatnet_hub_site`, which name the goatnet's founder: the
scaffold keeps the reference's value, which is right when the reference is a site
of the same goatnet. A file a generator writes (one
whose header says `GENERATED`, such as `pins.yml`, `cross-env.generated.yml` and the `peering-values.yml` that `goatbuilder federate allocate` writes)
is not copied: the scaffold names its generator to run once the site's inputs
are filled.

---

## Relay tier

An internet site's peers reach its management host through relays: small AWS
machines with public addresses under the goatnet's public zone. Each relay runs a
rathole server, whose TCP 443 carries the public enrolment endpoint back to the
management host through a tunnel the host dials out; coturn for STUN on 3478; and
goat-relay on 33073, with a publicly trusted certificate from Let's Encrypt (DNS-01
through Cloudflare where the relay TLS posture says `le-dns01`, otherwise HTTP-01 on
port 80) and a certbot hook that restarts goat-relay on every renewal. A founder builds its own relays. A joining site builds
none: phase 5 connects it to its founder's relays and phase 7 wires it into their
ingress. A LAN site skips this section.

The relays exist before phase 5. Phase 5 connects the management host to them, and
the credentials it connects with are written by `goat-relay-colocated.yml`, so on a new
goatnet the relay tier is built between phase 4 and phase 5. Phase 7 runs
`goat-relay-colocated.yml` again on the same hosts (a relay that holds its
certificate keeps it) and proves the certificate's unattended renewal.

| Step | Command or file | Done when |
|---|---|---|
| 1. Public zone and token | The goatnet's public zone (`zagros.example.org`) served by Cloudflare. A token for that zone with `Zone:Read` and `DNS:Edit` in `CLOUDFLARE_API_TOKEN_<SITE>`, under the secrets posture (Prep row 2) | the zone resolves publicly |
| 2. The site's configuration | `group_vars/<site>_hosts/vars.yml` with the internet keys: [`internet-site.example.yml`](../../ops/ansible/group_vars/_examples/internet-site.example.yml) lists them, with the LAN keys to remove | `standup-config-preflight.py <site>_hosts` passes |
| 3. Phases 1 to 4 | `goatbuilder standup <env> --site <site> --to 4`. Phase 3 generates `<SITE>_RELAY_SECRET`, which the relays share with NetBird management | the phase 3 values are listed after `direnv allow` |
| 4. Terraform tree | `terraform-<site>/main.tf`: one `module "relay_<name>"` per relay from [`terraform/modules/goat-relay`](../../terraform/modules/goat-relay/main.tf) with `rathole_ingress_enabled = true` and `coturn_enabled = true`, `round_robin_dns_name = "netbird"` for the enrolment apex, an S3 bucket the SSM connection stages files through, and two outputs: `relays` (per relay: `instance_id`, `region`, `relay_url`, `ssh_key_secret_name`, `rathole_secret_name`) and `ansible_ssm_bucket`. `goatlite-render.py` writes this file for a goatlite with `lite.internet` ([goatlite.md §6](../design/goatlite.md#6-growing-out-of-lite)); it is the shape to copy. Then `terraform apply` | each relay's name `goat-relay-<name>.<zone>` resolves to its address |
| 5. Relay TLS posture | A row `<site>) echo le-dns01 ;;` in [`relay-tls-posture.sh`](../../ops/ansible/inventory/relay-tls-posture.sh). Without it the next step stops (exit 71) | the row is in the file |
| 6. Relay inventory | `ops/ansible/inventory/generate-relays.sh <site> terraform-<site>` reads the two outputs and writes `inventory/hosts-<site>.ini`: each relay reached over AWS SSM, its SSH key from Secrets Manager. The controller needs the `community.aws` collection and the AWS Session Manager plugin | the file lists one row per relay |
| 7. The relays themselves | From `ops/ansible`: `../scripts/standup-relay-alias.sh <site>`, which writes `inventory/<site>-goat-relay-alias.ini` naming the relays `goat_relay_hosts`, then `../scripts/with-aws <profile> -- ansible-playbook -i inventory/hosts-<site>.ini -i inventory/<site>-goat-relay-alias.ini goat-relay-colocated.yml --skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true -e goat_relay_le_http01=true -e "relay_secret=$<SITE>_RELAY_SECRET" -e "cloudflare_api_token=$CLOUDFLARE_API_TOKEN_<SITE>"`, with the AWS profile of the relays' account (`GOAT_AWS_PROFILE`). These are the commands phase 7 runs; `goatbuilder standup <env> --site <site> --from 7 --to 7 --dry-run` prints them. The play installs goat-relay, coturn and rathole, takes each relay's certificate (DNS-01 under `le-dns01`, otherwise HTTP-01) with the renewal hook, and writes each relay's rathole credentials to its Secrets Manager entry | the play ends `failed=0` |
| 8. The rest of the run | `goatbuilder standup <env> --site <site> --from 5` | phase 5 shows one ESTABLISHED tunnel per relay; the run goes on as in [The run](#the-run) |

Done means the acceptance rows `relay-fleet-answers-if-declared`,
`relay-cert-system-trust`, `public-auth-fqdns-not-flagged`, `fresh-peer-enrolls`
and `fresh-peer-mesh-reaches-mgmt` pass in phase 13. The relay-health box (below)
is a separate, optional machine of the goatnet.

---

## Prerequisites — everything you need, in one place

**Tools (control node, once):**

```
brew install aws-vault direnv ansible go jq yq age            # + coreutils, curl, openssl
brew install hudochenkov/sshpass/sshpass                      # not in core Homebrew
ansible-galaxy collection install -r ops/ansible/requirements.yml
```

Every one is load-bearing:

| Tool | Fails without it |
|---|---|
| `yq` | phase 4 — `mint-site-certs.sh` parses the cert manifest with it |
| `sshpass` | before phase 2 — `seed-ssh-key.sh` consumes the factory password once |
| `go` | phase 4 — the name-snapshot signer and the CA/cert tooling are Go programs |
| `age` | the dev-CA blob is age-encrypted; no `age`, no CA key, no leaf certs |
| `aws-vault` | every ansible invocation wraps in it (`--no-session`, always) |

Versions are NOT pinned anywhere, including `ansible-core` — that gap is tracked
as C1/row 49 in the remediation plan and is the one prerequisite this list cannot
yet make reproducible.

**On site, for every machine:** a label printer with durable (laminated) tape. Every network technician or administrator and every platform engineer or administrator carries one for site work. Each machine is named in the site inventory before power-on and labelled at unboxing ([`bare-metal-install.md` section 5](bare-metal-install.md#5-standards-for-every-node-it-will-move), [ADR 1282](../adr/1282-machine-names-and-labels.md)), never later.

**Credentials (once per operator):** copy [`.envrc.example`](../../.envrc.example)
into `.envrc.local.d/*.envrc`, fill the placeholders (each carries a source
note), `direnv allow`. AWS via `aws-vault add <profile>` (OS keychain, never a
file; always `--no-session`). A new goatnet creates its own CA (`mint-site-certs.sh <site>
--mint-ca-only`); a site joining an existing goatnet gets that goatnet's CA key
(`ca.key.age`) and its roster seat from the goatnet's CA holder. Full
layout: `local-secrets-pattern.md`.

---

## The decisions that must be right

Three config choices are load-bearing for security or correctness, easy to get
wrong by pasting a default, and not caught by the preflight. Get these right in
your group vars *before* phase 1.

**1 — Encrypt the data disk (the default, not the exception).** A real host with
a data disk MUST encrypt it: [`os-baseline-and-luks.md`](../design/os-baseline-and-luks.md)
R4 requires data-at-rest encryption on every box carrying non-public data (STIG
V-260515, CSfC DAR CP), and the data disk is exactly where Postgres, audit logs,
`.env` files and TLS private keys live. Two settings move together and must
agree:

- `luks_volumes_mgmt_host` — copy the engaged shape from `zagros_prod_hosts/vars.yml`
  (a passphrase-backed `docker-data` volume). It lists `tang_client` for
  network-bound auto-unseal because it is multi-node; **drop `tang_client` on a
  single host** (tang needs two or more same-site nodes; alone, passphrase-only
  leaves the volume `noauto` — you type the passphrase at the console on each
  boot). Keep `passphrase` as the slot-0 break-glass.
- `docker_engine_data_root: /opt/docker-data`, `docker_engine_containerd_root:
  /opt/docker-data/containerd`, `require_docker_data_separate_mount: true` — so
  Docker's data lands on that encrypted mount and phase 1's host preflight
  *proves* it did on every later run.
- `<SITE>_A_LUKS_PASS` in `.envrc.local.d/20-host-access.envrc` must be the
  **real** passphrase — phase 2 encrypts the disk with it; a placeholder value
  encrypts your disk with a known throwaway string.

The **only** exception is a VM or a host with no second disk: set
`luks_volumes_mgmt_host: []` and the three docker keys to `/var/lib/docker` +
`false`. That runs unencrypted at rest — record the deviation in
`.groupvars-parity.yaml` so a later reader can tell it was a choice.

**2 — `site_admins` is you.** The dashboard admits only the emails listed there;
self-registration is off, and the reference copy names someone else. Rewrite it to
your `OWNER_EMAIL` before phase 5 — phase 6 creates that login identity.

**3 — The mesh IP couples to the router cert (internet only).** The Zenoh
router's server cert pins the mesh IP as a SAN, and enrollment (phase 8) assigns
that IP. If it changes, re-mint the router cert (phase 8) *before* phase 9, or
the router presents a cert for the wrong address.

---

## The run

A site that sets `intra_site_pair: true` declares its standby core machine
before the run: the config preflight refuses it (GB-625) unless `mesh_ip_b` is set and a
`router_role=B` host is under the site's group in `inventory/mgmt-hosts.ini`,
since the pair play reads both. Before enrolment (join-node's preflight runs
with `--before-enrolment`) a mesh placeholder such as `TBD_ZAGROS_MESH_IP_B`
stands for `mesh_ip_b`; the `router_role=B` line is required either way. Until
the second machine joins, the site sets
`intra_site_pair: false` and runs on one machine. Phase 1's input scan names
every variable site-bootstrap's gate asserts (the group's `required_env_vars`, or
its profile's entry in `profile_required_env_vars` in
`vars/site-required-env-vars.yml`), so a gate the scan
passed does not stop the first management-stack play. join-node checks the same
list in its phase 3, before the node changes (`standup-required-inputs.py <site> --env-gate`).

**Phase 1 is two gates, and the split is deliberate.** The config preflight reads
`group_vars` and contacts no host; the host preflight reads hosts and no
`group_vars`. A configuration can be complete and internally consistent for a
machine that does not match what it assumes, and every invariant the host gate
checks is one this repository already documents and that otherwise fails LATE —
during a play, after deployment, or not at all:

| Read | Why it fails late otherwise |
|---|---|
| Docker **and** containerd data-roots both on the Tier-3 NVMe | one left on the root disk fills it, and the node wedges |
| `net.ipv4/ipv6.ip_nonlocal_bind = 1` | a VIP cannot be bound before it is held; failover then reads as a service crash |
| `chrony-presync.service` ordered before chrony and docker | containers start against an unsynced clock, and certificate validity fails for reasons that have nothing to do with certificates |

It changes nothing, and a probe it cannot read is reported UNKNOWN rather than
passed — an unreadable probe is an unknown, and reporting one as a pass is the
substitution the phase exists to prevent.


The supported avenue (ADR 1201):

```
goatbuilder standup <env> --site <site> --dry-run    # print every phase and command for your profile; runs nothing
goatbuilder standup <env> --site <site>              # execute; pauses at manual steps
goatbuilder standup <env> --site <site> --from <n>   # resume after a manual step or a fixed failure
```

The documented alternative — the same phases, same order, kept functional:

```
ops/scripts/goat-standup.sh <site> --plan            # inspect the full plan for your profile; runs nothing
ops/scripts/goat-standup.sh <site>                   # execute; pauses at manual steps
ops/scripts/goat-standup.sh <site> --from <n>        # resume after a manual step or a fixed failure
```

`goatbuilder standup --dry-run` (and the script's `--plan`) prints the exact
command per phase for your profile — that printout is the always-current command
reference; there is no separate crib sheet to drift.
`GATE` = fail-closed check · `T` = operator-machine tool · `A` = ansible ·
`MANUAL` = a person's step · `A ∥` = a play that runs in the background beside
the phases. Phases are numbered 1 to 14 with no gaps; a LAN site skips the
internet-only phases 7 and 8, and phases 10 and 11 differ by profile.

The table is rendered from the phase catalog, `ops/phases/catalog.yaml`, which
is where its text is edited (`python3 ops/ci/check-phase-catalog.py --write`).
`goatbuilder explain standup <phase>` prints one phase's whole entry: why it
exists, what it changes, what it runs, the command by hand, and what to do when
it fails.

<!-- BEGIN generated: phase-catalog standup run -->

| # | Kind | Phase | What it does | Worked when |
|---|---|---|---|---|
| 1 | GATE | gates: config, inputs, declared ACL, env-door, hosts | Checks everything the run needs before any host changes: the site's group_vars (TBD sentinels, the file inventory, coupled facts, secret formats), every input the phases before the manual step will read, that the goatnet declares its NetBird ACL with no Default All->All, the env-door inventory for an off-profile transport, and the target hosts themselves (data roots, sysctls, the clock presync unit). A goatlite first renders its config surface from goatlite.yaml and creates its local secrets store. A joiner skips the ACL and env-door gates. | the config preflight prints `preflight OK`, the ACL gate prints `OK: '<site>' declares its ACL`, the host preflight prints `READY`; a failure names the file, host or invariant and what it read |
| 2 | A | host baseline + LUKS | Points apt at the site cache, installs the tang server, and sets up LUKS for the declared volumes, then brings the site's own nodes to the host baseline (docker and containerd data roots, sysctls, the clock presync unit): each host is encrypted before the baseline installs Docker, and LUKS runs again after the baseline to reopen what its reboot locked. On an obs-only run it does the same for the obs host, then its utility half (Forgejo). | `DockerRootDir` is the encrypted mount; on hardware `findmnt /opt/docker-data` shows the LUKS mapper |
| 3 | T | generate per-instance secrets | Generates the site's per-instance secrets (about thirty values: database passwords, the NetBird encryption key, cipher passphrases) into the declared secrets store. At a joining site (goatnet_founder: false) the values every site shares are taken from the founder's with join-node's step (join-site-secrets.py), compared with them by digest, and only the site's own are minted. | the site's `<SITE>_` values are listed after `direnv allow` (or read from the declared store) |
| 4 | T | mint leaf certs + name snapshot | Mints every leaf certificate the site's manifest names (a goatlite also mints its CA when it is missing), then, when the site sets name_snapshot_enabled, generates and signs the name-fallback snapshot. | `mint-site-certs.sh` reports every leaf present; no manifest-not-found |
| 5 | A + T | mgmt-stack (+ relay-connect on an internet site) | Runs site-bootstrap up to the account seed: the host gates, the NTP baseline, Postgres, NetBird management, signal and Traefik, everything that does not need Ory (a joiner runs site-bootstrap-for). An internet site then generates its relay inventory from terraform and connects to its relays, built before this phase ([Relay tier](#relay-tier)), with the rathole client; a joiner owns none and connects to its founder's, from the founder's relay inventory. | the play ends `failed=0`; `docker ps` shows postgres-a, signal-a and traefik `Up` (management-a restarts until phase 6); internet: one ESTABLISHED tunnel per relay |
| 6 | A | identity stack (Ory), then the rest of site-bootstrap | Deploys Ory (Kratos and Hydra), then runs the rest of site-bootstrap: it waits for the NetBird schema, seeds the account and prints the single-use setup key. A joiner seeds its data from the founder, re-runs site-bootstrap with Spock on, and wires Spock replication in both directions with the founder. In island mode (inter_site_spock_topology: explicit), every other peer the joiner names in inter_site_spock_peers is wired the same way, before the joiner's own wiring checks each one. | `docker ps` shows kratos and hydra `Up`, `hydra:4444/health/ready` returns ok; the play ends `failed=0` and prints the setup key |
| 7 | A + T | [internet] public TLS + relay tier | On an internet site: the public TLS certificate through ACME (DNS-01), the relay inventory generated from terraform, and the relay tier: goat-relay with the certbot deploy hook that reloads it on every renewal, coturn STUN and rathole, on the relay inventory's hosts, named goat_relay_hosts by inventory/<site>-goat-relay-alias.ini (written when the overlay keeps none). On a goatnet whose relays run the NetBird relay container, goat-relay replaces it on the same certificate. A joiner has no relay tier of its own: it takes its certificate on the token its group_vars declare and is wired into its founder's relay ingress. A LAN site skips this phase. | the issuer stops reading `TRAEFIK DEFAULT CERT`; the relay plays end `failed=0` |
| 8 | A + T | [internet] mesh-enroll the hosts | On an internet site: enrols each host into the mesh with a single-use key and the declared enrolment URL, then records the mesh IPs (group_vars, the mesh inventory, the cert manifest) and re-mints the router certificate. A founder whose goatnet declares a relay-health box enrols that box too and records its mesh address. A LAN site skips this phase. | each host's `netbird status` shows `Management: Connected` and a mesh IP; `standup-<site>-mesh-ips.json` names it |
| 9 | A + GATE | zenoh router + SPIRE server | Deploys the per-site zenoh router, bound to the host's mesh IP with the certificate from phase 4 or 8, and the SPIRE server on the site's first host for workload identity. A joiner first turns on signal federation with its founder, with join-node phase 13's own steps: a gate on both sites' declarations, the token and proxy on the joiner then the founder, the federation routers, the joiner's relay tunnel and pin, and the delivery proof; a joiner that declares it off gets the gate and a SKIP line. On an obs-only run it deploys the obs host's stack (Prometheus, Alertmanager, Grafana). | the router container `Up (healthy)` with a 7447 listener on the intended IP; `spire-server entry show` lists the grant-keyd entry; for a joiner, `signal-federation-verify.yml` passes, naming the directions a forward proved |
| 10 | A | dashboard and the site's service surface | On a LAN site: the LAN service surface (DNS, Traefik, STUN), the TLS routes for the mgmt stack with file certificates, and the dashboard. On an internet site: the dashboard and the OIDC clients. Then, on both, where the site's group_vars/<site>_hosts/vars.yml turns a fence on, the dashboard's fences (dashboard-fence-deploy.yml): the everyday fence where it sets dashboard_oauth2_proxy_enabled, through which Traefik already routes the dashboard, and the admin fence where it sets netbird_dashboard_split_enabled; each ends at once where its switch is off. | LAN: the dashboard is reachable on the LAN; internet: `dashboard-deploy` ends `failed=0` and the OIDC clients are registered |
| 11 | T + GATE + MANUAL | the bootstrap NetBird identity (made by the run on a founder, else the person's first login) | On a founder site that declares goatnet_founder: true, under a posture that keeps a store copy (env-file, sops, git-crypt, 1password), the run makes the bootstrap NetBird service user with the management image's own service-user commands, stores its token under the posture, reads it back, and only then switches it on; then a gate checks the token through the API (ADR 1274). Anywhere else (a joining site, a posture with no store copy) it is the person's step: log in at the dashboard, promote the admin, create the bootstrap token; the run prints the steps and stops, and a LAN site whose token is already available under the posture skips it. | automated: the step prints `minted <user>: ... stored ... read back, switched on, and checked`, or `nothing to do` on a re-run, and the gate prints the identity as verified; by hand: you can log in, the UI stops answering 403 after the promote re-run, and `<SITE>_NB_API_TOKEN` is exported |
| 12 | A + T + GATE | declared ACL, service identities, and the services | Applies the declared NetBird ACL (policies, then the Default-policy action; founder only) and checks the live account holds only it; on a founder, enrols a LAN site's own hosts on its mesh and puts the site's own hosts' peers in its INFRA group, once the site declares mesh_enrollment_url; mints the NetBird service identities the goatnet needs and checks each one live; then deploys the account baseline (founder only), mesh CoreDNS (internet; a founder serves its own zone, and a joining site, behind a gate on the founder's API token, serves a replica of the goatnet's zone as its own nameserver group, written through the founder's management, per ADR 1235), the portal, the pub/sub-state mirror (minting its bot on the obs host's Forgejo first, once), the onboarding intake, onboard-runner, grant-keyd, the id-admin console and isitup when the site's vars.yml enables them (on the founder mgmt host; not on a goatlite), and the opt-in synthetic vendors (onboarded into the portal's slot pool where the site's portal_identity_model is per-uuid-slot-pool; on any other portal model the step says so in one line and skips). A gate checks every input those plays read before they run. Last, where the goatnet declares assay_probe_enabled, installs the acceptance probe identity (a leaf from the goatnet's CA, the goat context assay-probe) on the first management machine, so phase 13 has a probe that can answer. On an internet founder whose goatnet declares a relay-health box, deploys the dead-man watcher on that box, the off-site receiver of the obs hosts Watchdog alert. | the ACL gate prints `OK: no All-group rule; every enabled policy is declared.`; the identity gate prints `OK: every required identity is present and verified.`; each play ends `failed=0`, and an add-on whose group_var is absent skips with its reason |
| 13 | GATE | acceptance suite | Derives the site's end state and acceptance values from its config and runs the acceptance suite: every provisioned aspect proven live and functional. On a goatlite it is off by default and prints the command to run it; --check runs it in the standup. | `run-acceptance.py` reports every eligible row PASS |
| 14 | A | rescue nodes + cross-goatnet surfaces | Converges the rescue nodes the site declares (the break-glass node, ADR 1114, and the network-jump host, ADR 1131), then deploys the relay-health role on this goatnet's own box and on no other. A joining site skips that step: the box is the goatnet's, stood up with its founder. The other goatnets' overviews gain the new goatnet when each is next deployed through its own release ladder. | each declared node's play ends `failed=0`; a class the site does not have prints its reason and skips; every box's `/goatnets.html` lists the goatnet |
| image-pull | A ∥ | image pull, in the background from phase 2 to phase 5 | Pulls every pinned image for the site's hosts in the background, at most four at a time, from the end of phase 2; it is joined before phase 5. It is skipped when phase 5 is outside --from/--to. | the join before phase 5 prints `N of N image(s) present` |
| relay-renewal-proof | A ∥ | the relay's renewal proof, in the background from phase 7 to phase 13 | On an internet site, runs certbot renew --dry-run on the relay (a full ACME round trip against the staging endpoint) in the background, from the end of phase 7's relay tier; it is joined before phase 13. Phase 7's relay tier then leaves the proof to it (relay_renewal_proof_later=true). When the run does not reach phase 13, the relay tier runs the proof itself, as before. A resume from phase 8 to 12 runs the proof again from its first step. The proof runs in its own process group; a run that stops before the join kills it. | the join before phase 13 prints the tail of its log, ending in certbot's congratulations line |
| observability-leg-host | A ∥ | observability leg `host`: the obs host's baseline, LUKS and Forgejo | On a site with an obs host, starts with phase 2 in the background: the obs host's site cache, Tang and LUKS, then its baseline, then LUKS again, then its utility half (the docker data root on the NVMe, then Forgejo). | its log `<state>/standup-<site>-obs-host.log` ends with `Forgejo GREEN` |
| observability-leg-stack | A ∥ | observability leg `stack`: Prometheus, Alertmanager, Grafana | On a site with an obs host, starts after phase 9 in the background: the obs host's stack (Prometheus, Alertmanager, Grafana), scraping the core host. On an internet site it first enrols the observability hosts on the mesh (a single-use key each), where their group declares mesh_enrollment_url: the stack publishes on the mesh address. | the play's opening gate passes and Prometheus shows every target `up` |

<!-- END generated: phase-catalog standup run -->

**Every goatnet with a relay tier gets its own relay-health box, and phase 14
refuses to run without one.** The box is the cloud EC2 that probes the goatnet's
relays from outside, serves its dashboard at `https://relay-health.<env>.goat.example/`,
and receives the host-net, zenoh-health and peer-name reports the goatnet's hosts
publish. Before phase 14:

1. **Terraform:** `module "relay_health_host"` (source
   `../terraform-zagros/modules/relay-health-host`) and the `relay-health.<env>`
   record on the goat.example zone in `terraform-<site>/`, copied from
   `terraform-zagros-dev/relay-health-host.tf`. Apply it before the stand-up with
   the setup key empty: a new goatnet has no NetBird account yet, so the box
   cannot enrol at first boot. An internet founder's phase 8 enrols it
   (`mesh-enroll-host.yml`, a single-use key minted on the first host) and
   records its mesh address in its inventory line and as `relay_health_mesh_ip`
   in the site's group_vars; phase 12 puts its peer in the INFRA group and
   deploys the dead-man watcher on it where its group declares
   `deadman_watch_enabled` (with `deadman_watch_off_site: true`: the obs hosts'
   heartbeat must leave the site). `check-cloud-parity.sh` fails the tree while
   `relay-health-cloud-host` is neither present nor declared absent.
2. **Dex:** add `https://relay-health.<env>.${var.domain_name}/oauth2/callback` to
   `oauth2_proxy_redirect_uris` in the cloud identity tree; apply `-target=module.dex[0]`.
3. **Inventory + group_vars:** `ops/ansible/inventory/<site>-relay-health.ini`
   (instance id and mesh IP from `terraform output relay_health_host`) and
   `group_vars/<site>_relay_health/vars.yml`, copied from zagros-dev's. Secrets:
   `<SITE>_RELAY_HEALTH_OAUTH2_COOKIE_SECRET` (`openssl rand -hex 16`) and
   `<SITE>_RELAY_HEALTH_ALLOWED_EMAILS`.
4. **Roster:** the goatnet's entry in `ops/goatnets/cross-env.yaml` (box, url,
   inventory, terraform), then `python3 ops/goatnets/render-cross-env.py`. That
   writes the box's overview wiring and, into every fleet-pins member group of the
   goatnet, the URLs its hosts publish to. CI (`render-cross-env.py --check`,
   `env-coverage` workflow) fails when the roster, a box's terraform, inventory or
   group_vars, or any generated file is out of step, when a hand-written group_vars
   file sets a generated URL, and when any group_vars value names a relay-health
   host that no box serves.

A goatnet with no relay tier declares `relay_health: {absent: <reason>}` instead,
and gets no box, no card and no publisher URLs.

**Phase 14 deploys this goatnet's own box and no other**
(`cross-env-apply.sh --require <site> --only <site>`). Standing one goatnet up
changes no host of another. The other goatnets' overviews are rendered from the
same roster and gain the new goatnet's card when each of them is next deployed:
`cross-env-apply.sh` without `--only` is that deploy for every box, it is a
change to every goatnet, and it goes through each goatnet's release ladder.

**Retiring a goatnet runs phase 14 in reverse.** Delete its entry from
`ops/pins/fleet-pins.yaml`, `ops/validation/goatnet-runners.yaml` and
`ops/goatnets/cross-env.yaml` in one change, re-render, merge, then run
`ops/goatnets/cross-env-apply.sh`. The redeploy removes the goatnet from every
overview and deletes its stored summary; destroy its box with its terraform tree.
Merging the change does none of that on its own: a retired goatnet stays on
every overview until the boxes are redeployed.

**Ordering is load-bearing:** Ory before account-seed; the schema wait before the
router; mesh-enroll before the router (it binds the mesh IP); cert + client before
the service. The driver encodes it so you do not have to. Account-seed is not a
phase of its own: it runs inside site-bootstrap's `after-ory` plays in phase 6. `--from`/`--to`
over a phase the profile skips runs nothing.

### Phase numbers

Phases are numbered 1 to 14, whole numbers, with no gaps and no lettered
sub-phases, in both avenues (`goat-standup.sh` and `goatbuilder standup`).
Before 2026-10-29 the numbering skipped 1–3 and 8 and lettered some steps; a
run, a note or a log from before then uses the old numbers:

| Old | Now | What |
|---|---|---|
| 0 (gates, incl. the host preflight once called 0b) | 1 | gates: config, inputs, ACL, door, hosts |
| 0 (host baseline) | 2 | host baseline + LUKS |
| 4 | 3 | per-instance secrets |
| 5, 5b | 4 | leaf certs + name snapshot |
| 6, 6b | 5 | mgmt stack, relay-connect |
| 7, 7a, 7b, 7c | 6 | identity stack, re-run site-bootstrap, the joiner's seed and mirror |
| 9, 9b, 9c | 7 | public TLS + relay tier |
| 10 | 8 | mesh enrolment (manual) |
| 11, 11b | 9 | router + SPIRE |
| 12 | 10 | dashboard + OIDC clients / LAN services |
| 12m | 11 | first login + the bootstrap NetBird token (manual) |
| 13 | 12 | declared ACL, service identities, services (the `--parallel` waves) |
| 14 | 13 | acceptance gate |
| 15 | 14 | rescue nodes + cross-goatnet surfaces |

`--from`/`--to` take the new numbers; a lettered id and `0` are refused with the
phase they became. The observability legs O1+O2 and O3 are now the `host` and
`stack` legs. `goatbuilder federate` and `peering-standup.sh` number their
phases 1–11 (were 0–10).

### The obs leg — built in parallel

Nothing on the obs host's *host half* (baseline, LUKS, docker data-root,
Forgejo) depends on the core host, so the driver starts it with phase 2 and lets
it run while the core goes through 2–6. The *stack half* scrapes the core
host, so it starts once the router is up. Each half is a background job with
its own log; the driver joins it at the first phase that needs it — Forgejo
before the phase-12 mirror deploy, the obs stack before the acceptance gate —
prints the log tail, and fails the run there if the leg failed. The legs are
idempotent: `goat-standup.sh <site> --obs-only` re-runs them in the foreground
(after filling `obs_scrape_targets`, after a fix, or after a **Docker
data-root rebuild on the obs host** — Forgejo's containers live in that root
and nothing else re-creates them, F-504);
`--skip-obs` defers the whole leg. `--plan` prints both halves labelled `∥`.

The driver decides for itself whether there is an obs host to build — the four
conditions in prep step 6 — and says which one is missing when there is
not. It never errors on a declared-but-not-yet-racked obs host: that is the
normal state of a site whose third box is on order, and the gate's obs rows
read `N/A` until it arrives.

---

### Second host site — the joiner path

A site whose `group_vars` declares `goatnet_founder: false` (ADR 1084) is a
*joiner*: it attaches to an existing goatnet instead of originating one, and the
driver runs the three-pass Spock join in place of the account seed. Set
`goatnet_founder: false` and `join_founder_site: <founder-site-id>` in the new
site's `vars.yml`; the driver reads both from config, never the command line —
setting it wrong seeds a second account into a replicated schema.

What the driver does differently, inside the same phases:

- **Pass 1** (phase 5) runs `site-bootstrap` with `participates_in_spock=false` —
  the account and schema are not seeded locally, they arrive by replication.
- **Pass 2** (phase 6, joiner-only) runs `site-seed-from-peer.yml`, the
  guarded data-only copy of identity + mesh state from the founder (the first
  host of the founder's `<join_founder_site>_hosts` group). A site that keeps
  its own `<site>-seed-from-peer.yml` gets that one instead. Such a copy says
  which version of the generic play it was made from, in a first line
  `# derived-from: site-seed-from-peer.yml sha256:<digest of that file>`.
  Right before running it, phase 6 checks that digest against the current
  generic play (`ops/scripts/check-site-play-current.py`). It refuses a copy
  with no such line, or one made from an older generic play, with GB-362: the
  copy would miss every fix the generic play gained since. A wrapper that
  imports `site-seed-from-peer.yml` instead of copying it needs no line.
- **Pass 3** (phase 6) re-runs `site-bootstrap` with Spock enabled, creating the
  `netbird_mgmt` subscriptions, and the joiner's `ory_narrow` node and repset
  without subscribing yet (`-e ory_spock_wire_subscriptions=false`).
- **Founder-side mirror** (phase 6, joiner-only) runs `spock-mesh-wire.yml` on
  the founder: Phase 7B (netbird) and Phase 7D (`ory_narrow`, kratos + hydra),
  so the founder has its own `ory_narrow` node and subscribes to the joiner.
- **Joiner again** (phase 6, joiner-only) runs `spock-mesh-wire.yml` on the
  joiner: it subscribes to the founder's `ory_narrow` and reconciles revocation
  history in both directions. Each side can subscribe only to a peer that
  already has its node, which is why Ory takes these three steps.

A joiner's bootstrap passes run `site-bootstrap-for.yml -e bootstrap_site=<site>`
(or the site's own `<site>-bootstrap.yml`), never `site-bootstrap.yml -e
site_id=<site>`: an extra `site_id` reaches every inventory host, and the Spock
roles then find no peer. A joiner that would wire no peer fails, naming that
cause. Its Postgres initialises with the founder's cluster encoding
(site-bootstrap Phase 1C).

One prerequisite the driver cannot supply and the config must: the founder's
`group_vars` must name this joiner as a peer (`inter_site_spock_peers` +
`spock_mesh_publisher_host` set to the joiner's mesh IP) before the mirror runs.
The full joiner mechanics, and why the passes cannot be reordered, are in
node-addition.md §4.

Signal federation between the two management nodes is not run by this
driver: after the joiner's Spock wiring, turn it on with the plays in
[signal-federation-pair.md](../design/signal-federation-pair.md) §"The sequence"
(`goatbuilder join-node <env> --site <joiner-site> --node <node> --class core
--dry-run` prints them as the `[signal federation]` steps of phase 13).
Its gate, `ops/scripts/signal-federation-check.py <joiner-site>`, refuses a
pair that is configured on one side only.

## Phase 8 — mesh-enroll, in full

*(internet profile only — a LAN host's router cert is already final from phase 4,
bound to the LAN IP, so there is no phase 8 on LAN.)*

Phase 8 is two scripted steps; the run does not stop here.

**Step 1, `mesh-enroll-host.yml -e target=<site>_hosts`**, per host, one at a time:

1. **The enrolment URL is the site's declared `mesh_enrollment_url`** (group_vars),
   and its port must agree with where the host resolves the name: `:443`
   when it resolves to the relays, `:8443` when it resolves to the host itself.
   The play resolves the name on the host and refuses a pair that disagrees,
   before any key exists. A mismatch would enrol the peer against the wrong
   entrypoint, get a 404 from the management API, and drop the host off its own
   mesh. Never point the name at loopback via `/etc/hosts`.
2. **The rosenpass flags come from `rosenpass_enabled`.** With it true the play
   appends `--enable-rosenpass --rosenpass-permissive`; without them a peer
   enrols PQ-less and stays that way, which the `rosenpass-pq-negotiated`
   acceptance row catches.
3. **A host already enrolled** (`netbird status --json` shows the management
   connection and a mesh IP) mints nothing and changes nothing. Otherwise a
   single-use key (one use, one hour, role bootstrap) is minted with
   `mgmt-host-bootstrap create-setup-key` on the site's first host, handed to
   `netbird up --setup-key-file` through a 0600 file under `/run` that is removed
   afterwards, and the play waits up to `mesh_enroll_wait_seconds` (180 s) for
   the management connection and a mesh IP.

It writes `~/.goat/state/standup-<site>-mesh-ips.json`: each host and its
mesh IP.

**Step 2, `standup-mesh-record.py <site> --ips <that file>`**, on the laptop:
`mesh_ip_a` / `mesh_ip_b` in the site's group_vars (the cert manifest's mesh-IP
placeholders resolve from them), each host's `ansible_host` in its
`inventory/mgmt-hosts-mesh.ini` line (a host with no line there keeps its
transport, and the step says so), a literal old mesh IP in the manifest's router
leaf, and then the router pair deleted and re-minted with
`mint-site-certs.sh <site> --only router`. A second run with the same IPs mints
nothing. Commit the group_vars, inventory and manifest changes with the site.

`ops/preflight-enrollment.sh` remains for an enrolment by hand: it checks the
netbird CLI, a stale `wt0`, the key's format, the management URL and clock skew,
and prints the `netbird up` line.

## Phase 9 — the router is bound, not just up

`failed=0` and a healthcheck are process-up signals; confirm the router is
actually bound and not crash-looping on a missing volume:

```
ssh $SSH_USER@$HOST_IP "sudo docker ps --filter name=<site>-zenoh-router --format '{{.Status}}'; \
  sudo ss -tlnp | grep 7447; \
  sudo docker logs <site>-zenoh-router --since 10m 2>&1 | grep -c 'Cannot find volume'"
```

Expect `Up (healthy)`, a `7447` listener on the intended IP (mesh `100.x` on
internet, the LAN IP on LAN — not `0.0.0.0`), and `0` volume errors. That the
fabric actually carries messages is proven by the acceptance gate and `goat top`,
not here.

## Phase 11 — first login, the browser step

The goatnet's bootstrap service identity is the NetBird credential phase 12
mints every other identity from.

**On a founder site the run makes it** ([ADR 1274](../adr/1274-standup-mints-the-bootstrap-netbird-token-through-the-management-image.md)), when the site's group_vars
declare `goatnet_founder: true` and the secrets posture keeps a store copy
(env-file, sops, git-crypt or 1password): `ops/scripts/standup-bootstrap-token.py`
makes the service user with the management image's own `service-user` commands,
stores the token under the posture, reads it back, switches it on, and checks
it; a gate then checks it again. Nothing pauses. Its refusals are GB-435 to
GB-439 (`goatbuilder explain GB-437`); each comes before anything is written.
On a management image built before these commands, GB-438 prints the steps
below with the site's names filled in, and the resume command,
and a re-run of a finished phase 11 does nothing. A person in the Ory admin group
(PLATFORM-ADMIN; on a goatlite, its admin) who signs in to the dashboard
afterwards is made a NetBird admin by the `netbird-admin-reconcile` timer phase
12 installs; a founder with no such person declared in `site_admins` promotes
nobody, and the manual route's step 3 does it.

**Anywhere else** (a joining site, a posture with no store copy: openbao,
vaultwarden, custom, env), the person makes it, because it can only be made
after someone signs in to the dashboard:

1. Enroll **your laptop** onto the mesh (`netbird up …`) and pin the four names
   a dashboard sign-in resolves in `/etc/hosts`, on one line at the site's first
   host's mesh address (`mesh_ip_a` in `group_vars/<site>_hosts/vars.yml`, which
   phase 8 records); `<zone>` is the site's `site_dns_zone`:

   ```
   <mesh_ip_a> dashboard.<site>.<zone> mgmt.<site>.<zone> oauth2.<site>.<zone> auth.<site>.<zone>
   ```

   `oauth2` is Hydra, the dashboard's sign-in authority; `auth` is Kratos. The
   run prints this line with the site and zone filled in. On a founder, read the
   one-time password from `/opt/mgmt-host/.bootstrap-passwords/<OWNER_EMAIL>.txt`
   on the host.
2. Log in at `https://dashboard.<site>.<zone>`.
3. Re-run the phase-10 `dashboard-deploy` line **once** — it promotes your fresh
   account to admin (the UI `403`s until then).
4. **Team → Service Users → Create Service User**: name `svc-<site>-netbird-infra`,
   role admin. **Create Token** on it. Add
   `export <SITE>_NB_API_TOKEN=<token>` to `.envrc.local.d/30-site-services.envrc`
   and store the token where the declared secrets posture says.

Resume with `--from 12`.

---

## Phase 12 — NetBird service identities

A goatnet's services read more than one NetBird token, and each belongs to a
named service user with its own revocation. `ops/netbird/service-identities.yaml`
lists them; this goatnet's `group_vars` decide which it needs. Phase 12 creates
the missing ones and refuses to continue until each required token exists and
authenticates as its service user.

```
ops/scripts/netbird-service-identities.py <site> --mint   # creates only what is missing
ops/scripts/netbird-service-identities.py <site> --live   # the gate
```

`--mint` creates each missing service user (role admin), mints a 365-day token
and stores it in the secret-store item the registry names. Under the 1Password
posture only a reference to that item (`op://...`, never the value) is appended
to `.envrc.local.d/30-site-services.refs`, and a token that cannot be stored is
deleted again. It never prints a token and never replaces one already set. The gate reports, per identity, whether it is
required and why, the service user, the variable, and whether the token
authenticated as that user:

| Identity | Service user | Variable | Required when |
|---|---|---|---|
| `netbird-infra` | `svc-<site>-netbird-infra` | `<SITE>_NB_API_TOKEN` | always (minted in phase 11) |
| `portal-mint` | `goat-portal-mint` | `<SITE>_PORTAL_NB_SVC_TOKEN` | `portal_mesh_key_mint_enabled` |
| `console-enrollwatch` | `svc-console-enrollwatch` | `<SITE>_ENROLLWATCH_NB_TOKEN` | `id_admin_console_enabled` |
| `provenance-guard` | `svc-<site>-provenance-guard` | `<SITE>_PROVENANCE_GUARD_NB_TOKEN` | `machine_provenance_guard_enabled` (default true) |
| `membership-reconcile` | `svc-<site>-membership-reconcile` | `<SITE>_NB_RECONCILE_TOKEN` | `mesh_membership_reconcile_enabled` (default true) |

The registry is the source of truth; this table is a reading of it on
2026-09-16. Every role that reads one of these tokens also refuses to deploy
while its token is empty, so skipping phase 12 stops the next deploy instead of
shipping a service without its capability. Design:
[`netbird-service-identities.md`](../design/netbird-service-identities.md).

**LAN sites** take the same browser step at the LAN dashboard: the laptop
resolves the zone through the box (set it as the laptop's DNS server, or pin the
dashboard, login and enrolment names to the box's address in the hosts file),
and the token goes where the declared secrets posture says
(`ops/secrets/posture.py hint <SITE>_NB_API_TOKEN`). The driver prints the steps
and pauses; when the token is already available under that posture it skips
phase 11 and says so.

## Verification — done means green, proven

The gate resolves every probe against a value set **derived from this goatnet's
own config** — phase 13 runs `generate-values.py <site>` first (reading
`group_vars` + the inventory: the zone, `mesh_ip_a`, the host address, the
`has_obs_host` / `intra_site_pair` / `name_snapshot_enabled` flags) and writes
`ops/validation/values-<site>.yaml`, then runs the suite against it. Without that
step every row resolves to `<UNRESOLVED>` and the gate renders no verdict at all.
To run it by hand:

```bash
python3 ops/validation/generate-values.py <site>
python3 ops/validation/run-acceptance.py --env <site> \
  --values ops/validation/values-<site>.yaml --all-eligible
```

The standup is complete when every applicable row is `PASS`. A probe that cannot
run is `UNKNOWN`, never a pass — read the report, not the exit code (`$?` is `0`
unless a row FAILs). Each row cites the defect it catches; the suite is both the
phase-13 gate and the standing regression surface.

**The obs host is graded too.** With `has_obs_host: true` the observability rows
(targets up, rules loaded, Alertmanager reached, deadman firing) apply, and with
a `pubsub-state.yml` group_var the `pubsub-state-forgejo-primary-up` row requires
the state-of-record primary to *answer* on the obs host — the mirror timer being
`active` proves nothing about it.

**Service coverage is exact, so a goatnet cannot finish missing services.**
`declared-service-actually-deployed` checks that the container behind *every*
service you declared in `isitup_services` is running on the host — one hard FAIL
per missing container, naming it — and `every-declared-service-resolves` checks
each one answers in the mesh DNS. Declaring a service you never deployed (or that
lost its route) fails the gate, by name; "stood up" therefore means the gate is
green, not that the ansible finished. An expected-`UNKNOWN`/`N/A`
list is normal — rows for hosts you do not have (a single-host site is `N/A` on
the observability and intra-site-pair rows), probes that need a live enrolled peer
or SSH to the host, or checks whose probe is not yet self-contained — and the
report names each with its reason. Design:
[`goatnet-acceptance-suite.md`](../design/goatnet-acceptance-suite.md).

**The gate also checks the public login surface is not flagged as dangerous.**
`public-auth-fqdns-not-flagged` runs the enrollment apex and every `access: public`
surface (`generate-values.py` derives the list into `public_auth_fqdns`) through
Google Safe Browsing. A fresh public login/consent domain gets flagged as social
engineering — Google shows enrollers a full-page red interstitial before they ever
reach the portal, and it reads as a phishing verdict, not the TLS error operators
go looking for. Grading it needs `SAFE_BROWSING_API_KEY` (a Google Cloud key with
the Safe Browsing API enabled) in the runner's environment; without it the row is
`UNKNOWN`, never a false pass. A `FAIL` names the flagged host — file a review
request in Google Search Console for the zone. Two things keep the flag from
happening in the first place: the zone pre-step below, and not exposing more auth
surface publicly than enrollment needs — a `lan`-profile goatnet has no public
login surface for Google to flag at all, and even on `internet` the only surfaces
that must be public are the enrollment apex and `dashboard`/`auth`.

---

## Troubleshooting / when you hit a gap

Until the cold-read drill passes clean, expect gaps. The contract: **any step
that needs improvisation or outside knowledge is a defect in the procedure, not
operator error.** For each gap — write down the phase, the exact command, the
exact error, and what you did instead; file it against
`standup-remediation-plan.md` with its
class; and if the cause was a wrong default, a missing config file, two settings
that must agree, or a silent failure, add the check to `standup-config-preflight.py`
or a row to the acceptance suite so the next standup cannot hit it. Known upstream
defects are tracked as issues (#382 and the ones it links), not in this document.

Quick triage for the most likely failures:

| Symptom | Likely cause | Fix |
|---|---|---|
| Phase 5 refuses at `NTP preflight FAILED ... exceeds the preflight ceiling of 200 ms` on a fresh box | the box booted under a second out; `makestep 1.0` does not step that, and chrony slews it for about half an hour per second | phase 2 steps the clock once at baseline, before anything runs; on a box whose baseline did not, `sudo chronyc makestep` on the box, then `--from 5` |
| `ansible-preflight` refuses to run | checkout behind or diverged from the remote main, a locally modified safety-critical playbook, or an unreachable registry namespace | read its message — the checkout case prints the exact `git pull` |
| preflight: `no group_vars dir` | group name mismatch | directory must be exactly `<group>` (underscores) |
| `manifest not found` in phase 4 | cert manifest not authored | prep step 7 above |
| `ansible-preflight`: "at least one live pin does not exist under that namespace" | the primary registry namespace is missing images that exist on the mirror | `export GHCR_ORG=goat-maintainer` in `00-site-identity.envrc`, `direnv allow`, re-run |
| a command fails on a variable you just added, and `direnv: loading` prints *after* the failure | the shell reloads direnv only at the next prompt, so the command ran with the old env | press Enter once, confirm with `echo $<var>`, re-run |
| the account seed stops at `wait for the netbird schema` and the play says "management-a cannot reach Hydra (hydra:4444)" | the whole `site-bootstrap.yml` was run on a site with no Ory yet; the management service needs the identity stack, which phase 6 installs before the seed | run phase 6 (`--from 6 --to 6`): it deploys Ory, then runs the rest of the site bootstrap, whose last step prints the setup-key banner |
| phase 9 fails: `range of CPUs is from 0.01 to N.00, as there are only N CPUs available` | the router's compose CPU cap exceeds the host's core count | set `goat_zenoh_cpus` below the core count in the group vars, re-run phase 9 |
| phase 9 fails pulling the zenoh image: `permission_denied: read_package` | the token cannot read that package under the org your checkout resolved | pull the other org from the host (swap `usareur-af`/`goat-maintainer`); if it works, pin `…_zenoh_image` to that org's digest and re-run |
| phase 9 refuses with GB-071, naming `~/.goat/state/<site>-leaves/router-cert.pem` (phase 1's input scan and `goatbuilder doctor --site` report the same line before any host is touched) | the router pair is not in the site manifest's `out_dir`, the one place plays read leaves from (the `goat_leaf` filter, #2165; a copy staged at `ops/enrollment/<site>/` by an older mint still counts) | `ops/scripts/mint-site-certs.sh <site> --only router` (a leaf already there is skipped), re-run. On a new goatnet with no CA yet the printed command ends `--mint-ca-if-missing`, which creates the CA first |
| `direnv allow` prints `SITE: No such file or directory` (or `SITE_UPPER`, …) | a `<placeholder>` was pasted literally — the shell reads unquoted `<…>` as a redirection | replace every `<…>` with your real value; none may remain in an envrc file |
| enrollment hangs / host off mesh (internet) | the URL and the DNS answer do not agree as a pair | phase 8 refuses it and names both; correct `mesh_enrollment_url` (Phase 8, item 1) |
| router serves wrong cert / crash-loops (internet) | router minted before enrollment, or a stale key | re-run phase 8 (`--from 8 --to 8`): it re-records the IPs and re-mints the router pair |
| **Cloudflare DNS-01 (phase 7):** issuer stays `TRAEFIK DEFAULT CERT` | the token is missing `Zone:DNS:Edit`, or is scoped to the wrong zone | fix the token scope, re-run phase 7 |
| dashboard loads but every panel is empty and `/api/policies` returns `403` | your account exists as a plain user — admin comes from the promote re-run | re-run the phase-10 dashboard-deploy once (Phase 13, step 3), refresh |
| login submits, then a 500: "Unable to accept OAuth 2.0 Login Challenge" | a login flow whose challenge expired — usually a stale tab | close the tab, start fresh from `https://dashboard.<site>.<zone>` |
| browser `403 Forbidden` on `dashboard.`/`auth.<site>.<zone>` | the login-surface IP allowlist (`lan_allowlist_cidr`) still carries the reference site's subnet | set it to your subnet in the group vars, re-run the phase-12 play |
| browser `403 Forbidden` on `dashboard.<site>.<zone>` while sign-in works | the LAN front door serves enrolment only (`lan_front_door_full_surface` is not set; [lan-front-door.md](../design/lan-front-door.md)) and the browser's machine reached the host's LAN address | open the dashboard from an enrolled machine at the host's mesh address, or set `lan_front_door_full_surface: true` and re-run `lan-traefik-routes.yml` |
| phase 13 prints many `UNKNOWN … unresolved vars` and FAILs against hosts you don't have | the gate ran without `--values`/`--deployed` | author the values file and pass the deployed list, re-run |
| any command errors `No such file or directory` on an `ops/…` path that exists | the terminal is not at the repo root (a previous block `cd`'d into a subdir) | `cd "$(git rev-parse --show-toplevel)"`, re-run |

---

## Related docs — none of these is this procedure

| Doc | Role |
|---|---|
| [`goatnet-buildout-overview.md`](goatnet-buildout-overview.md) | the build-out overview — big picture, host-node hardware, and time expectations; read before this |
| [`goatnet-standup-walkthrough.md`](goatnet-standup-walkthrough.md) | a phase-by-phase companion — plain + engineer read of each phase, the founder/joiner fork, and the per-phase acceptance criterion |
| [`goatnet-deployment-doctrine.md`](../design/goatnet-deployment-doctrine.md) | the principles that keep this one path from splitting — read before changing anything |
| `goatnet-turnkey-standup.md` | the *why* of the ordering + the automation design |
| `standup-remediation-plan.md` | the gap map (defect classes → mechanisms) governing what is left to build |
| `<env>-standup-runbook.md` (e.g. zagros-prod) | one filled-in execution instance with per-env values, relay-tier setup + hazards |
| `*-bringup.md` (nova, hobby, …) | historical per-env records — read for values, not sequence |
| `node-addition.md` | the adjacent job — the GOAT-Net already exists and one more node joins it |
