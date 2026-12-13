# GHCR private-pull pattern

Reusable shape for letting an Ansible-deployed role pull from a private
`ghcr.io/<org>/*` package without making the package public.

First adopter: the `brief` role (PR #106). Any future private GHCR
image — observability dashboards, partner-specific artifacts, in-house
operator tools — adopts the same shape by flipping one gate.

## Why private at all

Most goat-cluster images are public (panoscope, zenoh, etc.) because
the source is in the same public repo and there's no content-confidentiality
benefit to private packages. A package is kept private when one of:

- The image bundles content not in the source tree (e.g. `brief` bundles
  a briefing PDF + slide deck that are not in the tree).
- The image is built from a sibling private repo whose contents shouldn't
  leak by registry side-channel.
- The image leaks site topology / IPs / hostnames via baked-in config.

If none of those apply, prefer public — it sidesteps this whole pattern
and matches the panoscope precedent.

## Pattern shape

Every role that pulls a private GHCR image declares four defaults:

```yaml
# ops/ansible/roles/<role>/defaults/main.yml
<role>_pull_auth_enabled: false             # opt-in; default off so the
                                            # pattern doesn't fire when
                                            # the image is public
<role>_pull_registry: "ghcr.io"             # rarely needs override
<role>_pull_username: "<org>"             # GitHub org/user that owns
                                            # the package
<role>_pull_password: ""                    # set via group_vars or -e
```

In tasks/main.yml, add a login step **before** the image pull:

```yaml
- name: <role> | log target docker daemon in to private registry (when enabled)
  community.docker.docker_login:
    registry_url: "{{ <role>_pull_registry }}"
    username: "{{ <role>_pull_username }}"
    password: "{{ <role>_pull_password }}"
  become: true
  when:
    - <role>_pull_auth_enabled | bool
    - <role>_pull_password | length > 0
  no_log: true   # keep PAT out of ansible-playbook stdout
```

In the site's group_vars, opt in and source the PAT from a shared env var:

```yaml
# ops/ansible/group_vars/<site>_hosts/vars.yml
<role>_pull_auth_enabled: true
<role>_pull_password: "{{ lookup('env', 'GHCR_READ_TOKEN') }}"
```

## Shared `GHCR_READ_TOKEN`

A **single** PAT, scoped `read:packages` only, covers every private
`ghcr.io/<org>/*` package the operator workstation needs to deploy.
One token → one rotation event → one 1Password entry, regardless of how
many private packages exist.

- **Location:** `.envrc.local.d/10-cloud-and-thirdparty.envrc` →
  `export GHCR_READ_TOKEN='ghp_...'`
- **GitHub UI:** https://github.com/settings/tokens
- **Scope:** `read:packages` and nothing else. (NOT `repo`, NOT `admin`,
  NOT `write:packages`. Least-privilege is load-bearing — if the PAT
  leaks, the attacker can pull private images but can't push, can't
  read source, can't touch GitHub config.)
- **Expiration:** 1 year, calendared rotation. The PAT is the only
  attacker-usable artifact in the chain (the image is the destination).
- **Persistence on target:** `community.docker.docker_login` writes
  the credential to `/root/.docker/config.json` on the target host
  after first deploy. Subsequent pulls (CI rebuild → redeploy, future
  `:sha-<...>` pins) work without re-running the login task. PAT
  rotation triggers a re-run.

## The preflight verifies with the same token

`ops/scripts/ansible-preflight.sh` asks the registry whether every live pin
resolves under the namespace the play pulls from. When `GHCR_READ_TOKEN` is
set it asks with that token, the one the hosts pull with, so a pass means the
hosts can pull. Without it the checker uses `GHCR_TOKEN`, then
`MIRROR_GHCR_TOKEN`, then `gh auth token`.

The answer is recorded under `${XDG_CACHE_HOME:-$HOME/.cache}/goat/preflight`,
keyed on the pinned references, the namespace, the checker and the name of the
credential variable, and honored for 12 hours, so a stand-up asks the registry
once and not once per play. A check that could not verify says so once for
that tree state and never blocks the run. A pin that is missing from the
namespace is never recorded: it is checked and refused on every run.

## Each host reads its pinned images before a deploy changes it

Status: built. The controller's check above proves the token reads the
package; it says nothing about the host, which pulls with its own Docker
login. A host gets that login from the `docker-engine` role's `ghcr-login`
tasks (`roles/docker-engine/tasks/ghcr-login.yml`, which reads
`GHCR_READ_TOKEN` from the controller's environment), so a host that missed a
base run is not logged in.

`ops/ansible/tasks/ghcr-pull-preflight.yml` closes that gap for a deploy. It
runs those same `ghcr-login` tasks on each target host, then
`docker manifest inspect <pinned ref>` there for every image the deploy pins
from `ghcr.io/<ghcr_org>`. An image the host already holds by its digest is not read: the deploy does not
pull it (`files/pull-needed.py`), so a site that cannot reach ghcr.io still
deploys what it holds; `coordinated-upgrade.yml` reads its `target_image` even
when held, since its pull is a plain `docker pull` that asks the registry. The
federation-proxy image is read only when its compose profile is on, and the
postgres-a-spiffe-helper image only when `postgres_tls` is on or required or
the `.env` keeps its `postgres-tls` profile. A refusal
fails the host in seconds with
[GB-683](../reference/errors/GB-683.md), which says whether
`GHCR_READ_TOKEN` was unset on the controller or does not reach the package; a
login that fails is GB-683 too, before any read, with the token never printed. A
certificate the host does not trust, at the login or at the read, is GB-683 with its own message, naming the
host's trust (`/etc/docker/certs.d/ghcr.io` and the system store), never the token.
A network or registry error is tried again and reported as such, never as
GB-683. In check mode the host is logged in to nothing and nothing is read.

| Play | Where it runs | Images it reads |
|---|---|---|
| `mgmt-host.yml` | `pre_tasks`, before the `mgmt-host-compose-watch` pause and the roles; tag `always` | every image the stack's `.env` pins, from group_vars or else the key the `.env` already holds (`netbird_mgmt_image`, `signal_server_image`, `postgres_spock_image`, `mgmt_host_bootstrap_image`, the Ory, Traefik, federation-proxy and SPIFFE-helper images) |
| `coordinated-upgrade.yml` | phase 1, before the pause and the stop of `management-a`; `any_errors_fatal`, so one host's refusal stops every site | `target_image` |
| `ghcr-pull-preflight.yml` | on its own, for a deploy tool to run before a component's play: `-e target=<group> -e ghcr_preflight_var=<pin variable>` | the image that variable holds on each host; a host where it is not set to an image fails |
| `ops/scripts/deploy-component.sh` | before each group's component play (not for a release artifact), as `ghcr-pull-preflight.yml` with the component's pin variable, limited to the group or the `--node` machine, so it covers every host of the group even when the play's own `hosts:` names fewer; a refusal on any host fails that group with its play not run, since the group's hosts share its pin, while a host only unreachable during the read leaves the play to run and report its own hosts; a dropped connection is read once more, unless a host was already refused, and a refusal stands | the component's pinned image |

A host that fails here was not paused and had nothing changed.

## When to add the pattern to a new role

1. The image you want to pull is in a **private** `ghcr.io/<org>/*`
   package (verify visibility: `gh api -X GET /users/<org>/packages/container/<name> --jq .visibility`).
2. Adopt the four defaults shape in `defaults/main.yml`.
3. Add the `community.docker.docker_login` task before the image-pull
   task.
4. Flip `<role>_pull_auth_enabled: true` + source `_pull_password`
   from `GHCR_READ_TOKEN` in the site's `group_vars/<site>_hosts/vars.yml`.
5. Add a pre-flight bullet to the role's runbook pointing operators at
   the PAT-setup procedure (see `brief-runbook.md`
   §Pre-flight item 4 for the template).

## When **not** to use this

- **Public image:** if the package is public, the `docker pull` works
  without auth. Don't add the login step — it's unnecessary moving
  parts.
- **oci.goat substrate (Block 75 / ADR 0838):**
  once per-site `oci.goat/<service>` mirroring lands, pull-side auth
  shifts to the per-site mirror's posture (likely cosign + bundle-rooted,
  not GHCR PAT). This pattern is a v0 expedient — adequate for
  nova's trial-fabric scope, due to be superseded by the
  per-site-mirror substrate.

## Threat model

- **In-scope:** content-confidentiality of the image (e.g. brief's
  slides + briefing PDF). An attacker on the public internet cannot
  pull the image without the PAT.
- **Out-of-scope:** target-host disk forensics (the credential persists
  unencrypted in `/root/.docker/config.json`). The nova fabric is
  a trial-fabric posture; for higher-confidentiality deployments,
  rotate the PAT after each deploy and consider `docker logout` as a
  post-task.
- **PAT leak vectors:** chat transcripts, terminal history, `ps` output
  of a misbehaving ansible run that doesn't honor `no_log`, CI logs.
  The `no_log: true` on the login task is the single in-band mitigation;
  out-of-band mitigations are 1Password, fine scope, and rotation.

## Cross-refs

- Role first adopter: `ops/ansible/roles/brief/`
- Runbook PAT setup: `docs/operations/brief-runbook.md` §Pre-flight
- Future per-site mirror: ADR 0838 +
  `docs/design/oci-goat-substrate.md`
- Local secrets pattern: `docs/operations/local-secrets-pattern.md`
