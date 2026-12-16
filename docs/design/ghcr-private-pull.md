# GHCR private-pull pattern

How a goatnet's hosts pull a private `ghcr.io/<org>/*` package: with a
registry read token that expires within the hour, minted by goatbuilder for
each play and held only in the host's RAM, and with a check on each host that
it can read every pinned image before a deploy changes anything.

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

## The host's credential: a token that expires within the hour

Status: built; unmeasured against ghcr.io with a registry App token (the
helper and the pull paths are measured against a password-protected registry).

A host pulls private images with a registry read token that expires within an
hour and is held only in its RAM. goatbuilder mints the token on the controller
before each play, from a GitHub App (the registry App) installed on the
organization that owns the image packages. The App's private key stays in the
operator's secret store; no host holds anything that can mint a new token.

| Step | Where | What |
|---|---|---|
| Mint | `crates/goatbuilder/src/registry_token.rs`, called where each play is started: a deploy and its router play (`push.rs`), rollback (`play_rollback.rs`), release deploy (`release_deploy.rs`), admin stores (`admin_stores.rs`), standup phases (`standup::phases::site_phase_command`) and join-node play phases (`joinnode/execute.rs`). A dry run builds the same commands to print them and mints nothing; it prints the store probes where the real run starts them | signs a JWT with the App key (RS256), asks `POST /app/installations/<id>/access_tokens` for `{"permissions": {"packages": "read"}}`, and hands the token to the play as `GOAT_REGISTRY_READ_TOKEN`, and when it expires (GitHub's `expires_at`) as `GOAT_REGISTRY_READ_TOKEN_EXPIRES`. A held token is reused while it has 30 minutes left. The token is withheld from every line of output. A failure is GB-685, said once per run |
| Hold | `ops/ansible/roles/docker-engine/tasks/ghcr-login.yml` | writes the user name, the token and when it expires to `/run/goat/registry/ghcr.io` (root, 0600, in a 0700 directory), after checking the directory is on tmpfs; nothing is written when it is not. The token reaches the host on a command's standard input, never as a `copy` task's content, which Ansible stages in a temp file on disk |
| Read | `ops/ansible/roles/docker-engine/files/docker-credential-goat`, installed as `/usr/local/bin/docker-credential-goat` | `credHelpers: {"ghcr.io": "goat"}` in root's Docker config makes every pull on the host (`docker pull`, `docker compose pull`, `community.docker` modules, `docker manifest inspect`) ask the helper. `get` serves the file until a minute before the token expires and then answers that it holds none, so a later pull (a public image, or a host between deploys) goes anonymous instead of presenting an expired credential. `store` is refused, so `docker login` cannot write a credential back |
| Migrate | the same tasks | a stored `ghcr.io` login in root's Docker config is removed the first time a token is put in its place; other registries' logins and helpers are kept |

The App needs one permission, read access to packages, and is installed on the
packages the goatnet pins. goatbuilder reads three variables. Values in its own
environment are used as they are (a run under `ops/scripts/with-secrets`, or
values exported). Otherwise, when the App is declared in the secret store, as
`op://`, `bao://` or `bw://` references in the environment or in the
checkout's `.envrc.local.d/*.refs` files (`GOAT_REFS_DIR`), or as values a value
store holds, goatbuilder reads them once a run through
`ops/scripts/with-secrets`, which prints them to goatbuilder over a pipe, so
they are held in its memory only. A reference is never parsed as a value. That
read sets `GOAT_SECRETS_NO_MASKING=1`, which makes `with-secrets` run
`op run --no-masking`: `op run` otherwise conceals resolved values in a
command's output. A dry run runs neither read nor mint, and prints both probes
where a real run starts them, before its first play:

| Variable | Holds |
|---|---|
| `GOAT_REGISTRY_APP_ID` | the App's numeric id |
| `GOAT_REGISTRY_APP_INSTALLATION_ID` | its installation on the organization |
| `GOAT_REGISTRY_APP_KEY` | its private key, PEM |
| `GOAT_REGISTRY_APP_API` | optional: the GitHub API, for GitHub Enterprise Server; `https://` only (plain `http://` is accepted for a loopback address alone) |

`goatbuilder doctor` reports the row `secret:registry-app`: configured, declared
in the store, configured in part (GB-685), or not configured.

No token is written to the controller's disk or the host's disk on the way.
goatbuilder hands it to `ansible-playbook` in the environment; the task gives it
to the host in its module arguments, and with pipelining (`pipelining = true` in
`ops/ansible/ansible.cfg`) those travel over the SSH session with no temp file on
either side. A host reached without pipelining (an SSM connection) gets the
module, token included, as a file under its `remote_tmp` for the length of that
one task, which Ansible removes when the task ends.

Each play starts with at least 30 minutes of its token left. A pull later
than that in the same play fails with `unauthorized`; the run resumes from that
phase (`--from <phase>`) and mints a new token.

No script or unit the roles install pulls an image between deploys
(`ops/ansible/roles/*/files`, `*/templates`): `mgmt-host-compose-watch` restarts
services from the images the host holds. A host that reboots loses the token
and needs none until the next deploy.

### The long-lived token it replaces

`GHCR_READ_TOKEN`, a classic personal access token scoped `read:packages`,
is still accepted for one release: when goatbuilder mints no token, the same
tasks hold `GHCR_READ_TOKEN` in RAM the same way, and `goatbuilder doctor`
marks it deprecated. `GHCR_READ_TOKEN` also stays one of the names a role reads
a GitHub release with (`goat_get_github_token`); the minted token is never used
for that, since it carries no access to repository contents.

`ops/federation-e2e/live-host.sh` logs a test host in the same way: on a host
whose Docker asks the helper for ghcr.io it writes the token to the helper's
file, and its logout removes that file and leaves the role's Docker config.

### Roles that pull a private package

A role whose image is a private ghcr.io package includes the docker-engine
role's `tasks/ghcr-login.yml` before its pull (`grant-keyd`, and `goat-relay`
with `goat_relay_pull_auth_enabled`). No role runs `docker login` for ghcr.io:
with the helper in place, a stored login would be refused. A role pulling from
another registry keeps its own login.

## The preflight verifies with the same token

`ops/scripts/ansible-preflight.sh` asks the registry whether every live pin
resolves under the namespace the play pulls from. It asks with the token the
hosts pull with: `GOAT_REGISTRY_READ_TOKEN` when goatbuilder minted one for the
play, else `GHCR_READ_TOKEN`, so a pass means the hosts can pull. Without
either the checker uses `GHCR_TOKEN`, then `MIRROR_GHCR_TOKEN`, then
`gh auth token`.

The answer is recorded under `${XDG_CACHE_HOME:-$HOME/.cache}/goat/preflight`,
keyed on the pinned references, the namespace, the checker and the name of the
credential variable, and honored for 12 hours, so a stand-up asks the registry
once and not once per play. A check that could not verify says so once for
that tree state and never blocks the run. A pin that is missing from the
namespace is never recorded: it is checked and refused on every run.

## Each host reads its pinned images before a deploy changes it

Status: built. The controller's check above proves the token reads the
package; it says nothing about the host, which pulls with its own Docker
client. A host gets its credential from the `docker-engine` role's
`ghcr-login` tasks (`roles/docker-engine/tasks/ghcr-login.yml`, above), so a
host that missed a base run holds none.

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
[GB-683](../reference/errors/GB-683.md), which says whether the controller gave
the host no token or the token does not reach the package; a credential that
cannot be put in place (a token directory not on tmpfs) or cannot read the
private probe package is GB-683 too, before any read, with the token never
printed. A certificate the host does not trust, at the probe or at the read, is
GB-683 with its own message, naming the
host's trust (`/etc/docker/certs.d/ghcr.io` and the system store), never the token.
A network or registry error is tried again and reported as such, never as
GB-683. In check mode the host is given no credential and nothing is read.

| Play | Where it runs | Images it reads |
|---|---|---|
| `mgmt-host.yml` | `pre_tasks`, before the `mgmt-host-compose-watch` pause and the roles; tag `always` | every image the stack's `.env` pins, from group_vars or else the key the `.env` already holds (`netbird_mgmt_image`, `signal_server_image`, `postgres_spock_image`, `mgmt_host_bootstrap_image`, the Ory, Traefik, federation-proxy and SPIFFE-helper images) |
| `coordinated-upgrade.yml` | phase 1, before the pause and the stop of `management-a`; `any_errors_fatal`, so one host's refusal stops every site | `target_image` |
| `ghcr-pull-preflight.yml` | on its own, for a deploy tool to run before a component's play: `-e target=<group> -e ghcr_preflight_var=<pin variable>` | the image that variable holds on each host; a host where it is not set to an image fails |
| `ops/scripts/deploy-component.sh` | before each group's component play (not for a release artifact), as `ghcr-pull-preflight.yml` with the component's pin variable, limited to the group or the `--node` machine, so it covers every host of the group even when the play's own `hosts:` names fewer; a refusal on any host fails that group with its play not run, since the group's hosts share its pin, while a host only unreachable during the read leaves the play to run and report its own hosts; a dropped connection is read once more, unless a host was already refused, and a refusal stands | the component's pinned image |

A host that fails here was not paused and had nothing changed.

## Adding a private package to a role

1. Check the package is private:
   `gh api /orgs/<org>/packages/container/<name> --jq .visibility`.
2. Before the role's pull, include the docker-engine role's credential tasks:
   `ansible.builtin.include_tasks: "{{ role_path }}/../docker-engine/tasks/ghcr-login.yml"`,
   applied with `become: true`.
3. Install the registry App on the package (the App's installation must
   cover it).

## Threat model

- **In scope:** the image's content. Without a token that reaches the
  package, nobody pulls it.
- **The token on a host** reads packages and nothing else, for at most an
  hour, and is gone on reboot. A copy taken from a host's RAM stops working
  within the hour; a host cannot mint another.
- **The App key** can mint tokens for every package the installation covers.
  It is held in the operator's secret store and resolved for one command at a
  time; it is never written to a host or a file in the checkout.
- **Output:** the minted token is withheld from goatbuilder's output; the
  Ansible tasks that write it, and that read and write root's Docker config,
  are `no_log`.

## Cross-refs

- Minting: `crates/goatbuilder/src/registry_token.rs`; errors
  [GB-685](../reference/errors/GB-685.md) and [GB-683](../reference/errors/GB-683.md)
- Host credential: `ops/ansible/roles/docker-engine/tasks/ghcr-login.yml`,
  `ops/ansible/roles/docker-engine/files/docker-credential-goat`
