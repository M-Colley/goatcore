# goat-zenoh-portal role

Deploys the **vendor self-service portal + message inspector** for the
Zenoh trial fabric onto a single host. Per design at
`docs/design/zenoh-trial-fabric.md`
§"Vendor self-service portal + inspector."

## What it deploys

- A docker-compose stack with one container running the
  `ghcr.io/<ghcr_org>/goat-zenoh-portal:<tag>` image (built from
  `ops/goat-zenoh-portal/Dockerfile`).
- A persistent volume holding the SQLite registry + minted vendor
  tarballs.
- Bind-mounts for the **live** zenohd config-dir + the per-vendor
  rocksdb storage parent dir. The portal applies marker-based
  incremental edits to the live `config.json5` on vendor approval,
  mkdirs the per-vendor storage dir, and pushes the change to the
  running router through admin-REST. No Docker socket is mounted
  unless `portal_acl_docker_socket` is set (GHSA-6828): a mesh-facing
  service holding it is root on the host, and the SIGHUP it would send
  is ignored by zenohd 1.9. No shell-out (compatible with the Chainguard
  distroless image).
- A bind-mount of the operator's age-identity file (read-only) so the
  portal can shell out to `cert-sign --age-identity ...` for vendor
  mint, AND a bind-mount of the goatnet's CA bundle directory.
- A Traefik route (mesh-only; **no public DNS**) at
  `portal.<trial-zone>` per the operator's `site_dns_zone`.

## Variables (defaults in `defaults/main.yml`)

| Variable | Purpose | Default |
|---|---|---|
| `portal_image` | image ref | none: the goatnet's pin sets it |
| `portal_listen_port` | host port on the loopback | `8090` |
| `portal_data_dir` | base for SQLite + bundle tarballs | `/opt/goat-zenoh-portal` |
| `portal_zenoh_rest_url` | zenohd REST plugin URL | `http://zenohd:8000` |
| `portal_acl_config_path` | live zenohd `config.json5` the portal edits in place | `/etc/goat-zenoh/config.json5` |
| `portal_acl_container_name` | zenohd container — target of the opt-in SIGHUP | `goat-zenoh-router` |
| `portal_router_rest_url` | the router's REST port on this host, polled at `/@/local/router` after the portal starts (`tasks/router-wait.yml`) | `http://127.0.0.1:{{ goat_zenoh_rest_port \| default(8000) }}` |
| `portal_slot_reload_unit` | the slot-fragment reload unit the goat-zenoh role installs; with none on this host the role does not wait | `{{ zenoh_stack }}-slot-fragment-reload.service` |
| `portal_router_wait_retries`, `portal_router_wait_delay` | how long the role waits for the recreated router to answer before it stops with GB-576 | `100`, `3` (300 s) |
| `portal_slot_reload_script` | the reload script the goat-zenoh role installs; the role runs it with `--check` until the router has loaded the portal's fragment, and refuses with GB-640 first when the script does not offer `--check` (deploy the router, phase 9) | `/usr/local/sbin/{{ zenoh_stack }}-slot-fragment-reload` |
| `portal_router_load_retries`, `portal_router_load_delay` | how long it waits for that load, longer than the reload's 300 s batch window | `40`, `10` (400 s) |
| `portal_router_render_retries`, `portal_router_render_delay` | how long it waits for the portal's boot render of the slot fragment | `30`, `2` |
| `portal_acl_docker_socket` | Docker Engine API socket for the opt-in router SIGHUP. Empty: no socket is mounted and no signal is sent. Set, it is mounted read-write and regrouped to the portal's gid, which makes the portal root on the host (GHSA-6828); zenohd 1.9 ignores SIGHUP, so leave it empty | `""` |
| `portal_docker_host_socket`, `portal_docker_socket_group` | with `portal_acl_docker_socket` empty, a socket at this path that an earlier deploy left with the portal's gid (65532) is given back to this group, mode 0660 (`tasks/docker-socket.yml`) | `/var/run/docker.sock`, `docker` |
| `portal_db_tls` (goat-zenoh-portal-store) | true: the registry and NetBird ledger connection strings use `sslmode=verify-full` and the portal's SVID; the `goat-zenoh-portal-spiffe-helper` sidecar writes it into `portal_svid_dir`, mounted read only as `/svid`, and the role waits for its three files before the portal starts (`tasks/db-tls.yml`). Needs `portal_store` postgres, this host's SPIRE agent socket and the spiffe-helper image pinned by digest. False removes the helper and its files | `false` |
| `portal_svid_dir`, `portal_spire_socket_dir`, `portal_spire_uid` | the SVID directory on the host, the SPIRE agent's socket directory, and the user the helper runs as (the portal image's) | `/var/lib/goat-zenoh-portal-svid`, `/run/spire/sockets`, `65532` |
| `portal_acl_storage_dir_prefix` | per-vendor rocksdb parent dir | `/var/lib/goat-zenoh/rocksdb` |
| `portal_acl_reload_fake` | skip SIGHUP step (marker edits still run) | `false` |
| `portal_ca_bundle_dir` | mounted ro into container | `/etc/<site_id>-ca` |
| `portal_age_identity_path` | mounted ro into container | `/etc/<site_id>-age/keys.txt` |
| `portal_ca_root_cert` | path inside container | `/etc/<site_id>-ca/root-cert.pem` |
| `portal_onboarding_packet_path` | mounted ro inside container | `/etc/goat-zenoh-portal/zenoh-trial-onboarding.md` |
| `portal_operator_api_key` | env-supplied; required | (env: `PORTAL_OPERATOR_API_KEY`) |
| `portal_operator_approval_required` | flips first-cohort vendor approval | `true` |
| `portal_traefik_host` | Traefik router rule | `portal.{{ site_dns_zone }}` |
| `portal_sunset_date` | shown in UI banner | `""` |
| `portal_site`, `portal_hub_site` | this site's Spock node name and the goatnet's hub, rendered as `GOAT_SITE` and `GOAT_HUB_SITE`; from `goatnet_site` (host_vars) and `goatnet_hub_site` (group_vars). The portal logs both at start. No `goatnet_site`: neither is rendered, single-site. A site without a hub fails the deploy | `""`, `""` |
| `portal_slot_ranges` | each site's share of the slot pool, `site:lo-hi,...`, rendered as `PORTAL_SLOT_RANGES`; from `goatnet_slot_ranges` (group_vars), the same list at every site. Required when `goatnet_site` is set, on a goatnet of one site too: remove `goatnet_site` to run single-site, or declare its one range. The portal refuses a start whose list differs from the ranges its registry holds | `""` |
| `portal_release_sets` | this goatnet's release sets, `[{set, prefix, members}]` in the shape of `ops/permissions/release-sets.yaml`; declared in the goatnet's `group_vars/<site>_hosts/data-access.yml`. Non-empty: the role renders the portal's registry from it (`templates/release-sets.yaml.j2`). Empty: the deploy fails unless `portal_release_sets_use_example` is true | `[]` |
| `portal_release_sets_use_example` | with no `portal_release_sets`, install the example registry `ops/permissions/release-sets.yaml`; otherwise the deploy fails (`tasks/release-sets-guard.yml`), and phase 1's config preflight (`ops/scripts/standup-config-preflight.py`) refuses the goatnet first, GB-573 | true on the example goatnet (`site_id` zagros, zagros-*), else `false` |
| `portal_release_sets_path` | where the registry lands on the host; `""` disables the Data-Access release reveal | `{{ portal_data_dir }}/release-sets.yaml` |
| `portal_carriage_signer_key_pem`, `portal_carriage_signer_cert_pem` | the pod-carriage generation signer (ADR 1251): ECDSA P-256 key and its certificate, PEM. Supplied by the goatnet overlay from its own prefixed environment names (`<SITE>_PORTAL_CARRIAGE_SIGNER_KEY_PEM` / `_CERT_PEM` through `with-secrets`); the role reads no environment for them. Both set: written to `portal_carriage_dir` (key 0600), mounted read-only, `PORTAL_CARRIAGE_SIGNER_KEY/_CERT` set. Both empty: carriage unconfigured, one line says so (`tasks/carriage-signer.yml`) | `""` |
| `portal_carriage_enabled` | refuse the deploy unless both signer PEMs are set | `false` |
| `portal_carriage_max_rule_days`, `portal_carriage_reactivation_days`, `portal_carriage_read` | goatnet carriage settings passed to the portal | `90`, `183`, `*/**` |
| `portal_max_streams_per_principal` | concurrent `/api/topics/stream` connections one org or slot key may hold (operators exempt); rendered as `PORTAL_MAX_STREAMS_PER_PRINCIPAL` only when set. Raise it where people share one org key; `0` turns the cap off | `""` (the portal's default, 8) |

## Prerequisites

- Docker + docker-compose-plugin on the host (the existing mgmt-host
  baseline covers this).
- The goat-zenoh role's zenohd container running on the same host
  so `portal_acl_config_path` (the same live `config.json5` zenohd reads)
  is bind-mounted into the portal. The portal gets no Docker socket by
  default; ACL edits reach the running router through admin-REST or at
  its next restart.
- An age-identity file at `portal_age_identity_path` containing the
  operator's age private key — used by `cert-sign` to decrypt the
  goatnet's CA key for per-vendor leaf issuance.
- A `cert-sign` binary on the host PATH **inside the container**.
  Achieved by either (a) using the goat-zenoh-portal image that already
  bundles `cert-sign`, or (b) bind-mounting a host-side `cert-sign`
  into `/usr/local/bin/cert-sign` of the container. Defaults assume (b).
  The role builds and installs it from this checkout when it is missing.
- The Subject O of minted leaves is `portal_cert_sign_org`, defaulting to
  `goat_cert_organization` (the same fact the operator plays pass to
  cert-sign). It reaches the portal as `PORTAL_CERT_SIGN_ORG` and the portal
  passes `cert-sign --org`; empty omits the flag and cert-sign's built-in
  default applies. When the pinned image reads the setting and the host
  cert-sign predates `--org`, the role rebuilds cert-sign from this checkout
  and restarts the portal.
- (Optional) A `bundle-create` binary on the host, same placement pattern
  as `cert-sign`, to mint the goat-cli `.cbor` into the vendor tarball.
  OFF by default (`portal_bundle_create_bin: ""`). To enable: build
  `bundle-create` **with `-tags nopiv`** — that drops the piv-go/YubiKey
  dependency (prod mode is unavailable; the portal only ever mints in
  age/dev mode), so it builds CGO-free and fully static, cross-compilable
  from any host and runnable in the distroless portal container:

      cd ops/enrollment
      CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -tags nopiv \
        -trimpath -ldflags '-s -w' -o bundle-create ./cmd/bundle-create

  Place the binary on the host (e.g. `/usr/local/bin/bundle-create`,
  `chmod 0755`), then set `portal_bundle_create_bin` to that path in
  group_vars and redeploy. Setting the path before the binary exists fails
  the bind-mount.

## What this role does NOT do

- Deploy `zenohd` itself (`roles/goat-zenoh/`).
- Mint the goatnet's CA root or seed the age identity (an operator
  ceremony).
- Provision a public DNS record. Trial fabric is mesh-only.

## Tests

`tests/syntax-check.sh` runs `ansible-playbook --syntax-check` against
a parse-only fixture. Behavioral coverage rides the portal's own Go
test suite (`go test ./...` in `ops/goat-zenoh-portal/`).
