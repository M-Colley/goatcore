# The LAN front door

On a goatnet that enrolls devices over its local network, the mgmt host's
Traefik (`ops/ansible/lan-traefik-routes.yml`, rendering
`templates/lan-traefik/lan-mgmt-dynamic.yml.j2`) serves the site LAN only what a
new device needs to enroll into NetBird. The NetBird dashboard, the rest of the
sign-in service, management's REST API, the identity console and every
per-service router that names `lan-mesh-allowlist@file` are reachable only
through NetBird.

The rule it serves: every connection between the goatnet's machines travels
inside a NetBird tunnel. The one exception is enrollment, before a device has
joined the mesh. NetBird's management and signal gRPC services are both the
enrollment endpoint and, after it, the peer's control channel; they stay off the
mesh because a control plane cannot ride the mesh it manages.

Status: **built** (the routers, the switch, the refusal and their render tests);
**not measured** on a running goatnet. A goatlite, and a site scaffolded from
the example site, carries `lan_front_door_full_surface: true` (below).

## What the LAN reaches

| Host | Requests | Who makes them, and when |
|---|---|---|
| `public_mgmt_fqdn` (`netbird.<zone>`) | `PathPrefix(/management.ManagementService/)` | the NetBird client: `GetServerKey`, `Login` with a setup key or a JWT, `GetPKCEAuthorizationFlow`, then `Sync` for as long as it runs |
| `public_mgmt_fqdn` | `PathPrefix(/signalexchange.SignalExchange/)` | the NetBird client, to set up peer connections |
| `oauth2.<site>.<zone>` | `Path(/oauth2/auth)`, `Path(/oauth2/token)` | SSO enrollment (`netbird up` without a setup key): the browser's PKCE authorization request, then the client's code-for-token exchange |
| `auth.<site>.<zone>`, Kratos | `PathPrefix` `/self-service/login`, `/self-service/recovery`, `/self-service/verification`, `/self-service/settings`, `/self-service/methods/oidc/callback/`; `Path(/.well-known/ory/webauthn.js)` | the person at that device: sign-in during the PKCE flow, including the return from an upstream identity provider where `icam_federation` declares one; first, from an administrator's recovery code, setting a password or passkey (recovery, then settings); verification; the passkey script |
| `auth.<site>.<zone>`, selfservice-ui | `Path` `/login`, `/consent`, `/error`, `/recovery`, `/verification`, `/settings`, `/` and `/welcome` (where Kratos returns the browser after recovery, settings and a sign-in with no OAuth2 request: `default_browser_return_url`); the static files `/theme.css`, `/style.css`, `/main.css`, `/auth-layout.css`, `/content-layout.css`, `/favico.png`, `/ory-small.svg`, `/ory-logo.svg`, `PathPrefix(/assets/)` | the pages of those flows, Hydra's consent and error pages, and what they load |

The NetBird routers carry no IP allowlist: a device dials them from any LAN
address. The identity routers carry `lan-enroll-allowlist`: the site LAN
(`lan_allowlist_cidr`), the mesh (`100.64.0.0/10`) and the mgmt Docker network.
Each enrollment router has a higher priority than the mesh-only router on its
name, which takes every other path.

Not on the LAN: management's REST API (`/api` on the apex and on
`mgmt.<site>`), the dashboard, `mgmt-read.<site>`, the identity console at
`admin.auth.<site>`, Kratos's sessions, logout, registration, schemas and
health, selfservice-ui's `/sessions` and `/logout`, and Hydra's
discovery, JWKS, userinfo and logout. Management and the oauth2-proxy
containers reach Hydra from the mgmt Docker network, which `lan-mesh-allowlist`
admits.

The device-authorization flow is not on the LAN: Hydra's device grant is off at
its pin, so management offers only PKCE (`templates/management.json.j2`). A site
that turns the device grant on adds `/oauth2/device/auth` and the device
verification page to `lan-hydra-enroll`; designed, not built.

### How the list was established

From the code at the pins, read for every request the enrollment makes:

| Part | Source read | What it gives |
|---|---|---|
| NetBird client | `shared/management/proto/management.proto` and `shared/signal/proto/signalexchange.proto` in the NetBird fork; `client/internal/auth/pkce_flow.go` | the two gRPC services; the PKCE flow calls only the authorization and token endpoints management hands it, and runs its redirect listener on the device itself (`http://localhost:53000/`) |
| management | `ops/ansible/templates/management.json.j2` | PKCE configured, device flow absent; management fetches Hydra's discovery and JWKS itself, from the mgmt Docker network |
| Kratos | `ops/ansible/roles/ory/templates/ory/kratos.yaml.j2` | each flow's `ui_url` on `auth.<site>`; the return URL `auth.<site>/`; registration disabled; recovery by code; the `oidc` method and its callback where `icam_federation` lists providers |
| Hydra | `ops/ansible/roles/ory/templates/ory/hydra.yaml.j2` | login, consent, logout and error pages on `auth.<site>` |
| selfservice-ui | `oryd/kratos-selfservice-ui-node` v1.3.1: `src/index.ts`, `src/routes/*.ts`, `public/`, the views' asset links, and `@ory/elements-markup` 0.5.0's `dist/` | the page routes and every static file the pages load; the goat image (`ops/ory-consent/`) patches handlers and one view, and adds no route |

A request trace of an enrollment through this door (the VM founder harness,
`ops/e2e/vm/founder.sh`, run with the switch off) is designed, not built: it
needs the DNS change below first.

## The full-surface switch

`lan_front_door_full_surface: true` puts the site LAN in `lan-mesh-allowlist`
and leaves the apex's other paths open, so every router admits the LAN. The
enrollment routers are the same with or without it.

A goatlite sets it (`ops/scripts/goatlite-render.py`, LAN profile), and so does
the example site `group_vars/_examples/zagros_hosts` that new LAN sites are
scaffolded from: a goatlite's zone answers every name with the box's LAN
address, which is also its `mesh_ip_a`.

Without the switch, enrolled machines reach everything but enrollment at the
host's mesh address, so `lan-traefik-routes.yml` requires `mesh_ip_a` to be a
NetBird address (`100.64.0.0/10`) and otherwise stops with GB-679 before it
changes anything.

## What the enrollment-only door needs on a goatlite

Designed, not built:

1. The LAN zone answers the box's mesh address for every name that is not an
   enrollment name (all but `netbird.<zone>`, `auth.<site>` and `oauth2.<site>`),
   and `mesh_ip_a` holds that address. The address exists only once the box has
   enrolled on its own mesh.
2. The first administrator signs in to the dashboard (phase 11) from a machine
   already enrolled on the goatnet's mesh, so that machine's enrollment comes
   before phase 11.

With both, a goatlite drops the switch.

## Tests

`tests/test_lan_front_door_enrollment.py` renders the template with the
read-only dashboard and the identity console on and off. Without the switch, the
routers that admit the site LAN, by name and rule, must equal the table above;
every router admits the mesh; the dashboard, admin and catch-all routers do not
admit the LAN; each enrollment router outranks its name's catch-all. With the
switch, every router but the refusal routers admits the LAN and the apex has no
allowlist. It also checks GB-679's address test and its place before the render,
and that a goatlite's render and the example site carry the switch.
`tests/test_mesh_allowlist_ingress.py` admits `lan_allowlist_cidr` in
`lan-enroll-allowlist` and `lan-mesh-allowlist` only.
