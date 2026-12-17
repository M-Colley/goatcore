# goat-cli — error code namespace

Source of truth for the stable error codes emitted by `goat`. Every
code lands here with one-line meaning + remediation. The Phase E
`goat explain <code>` subcommand reads from this doc; scripts grep on
the codes; the code strings are stable across releases.

Adding a code: append a row below, a `GoatError` variant in
`crates/goat-cli/src/errors.rs`, and the entry in `ops/errors/catalog.yaml`
(the catalog `goat explain` reads, shared with goatbuilder — ADR 1199,
[error-interpretation.md](error-interpretation.md)). All three land in the
same commit; `ops/ci/check-error-catalog.py` refuses a drift between them.

## Error codes

| Code | Meaning | Exit code | Remediation |
|---|---|---|---|
| `E_PROFILE_MISSING` | `goat <subcommand>` invoked before `goat profile init`, or the referenced context lacks `profile.toml` / cert / key. | 3 | `goat profile init <bundle.cbor>` or pass `--context <name>` if the bundle is for a non-default context. |
| `E_PROFILE_DENIED` | The profile exists but this user cannot read it (permission denied — e.g. a root-owned 0700 profile dir probed without sudo). | 3 | `sudo chown -R $USER ~/.goat`, or re-run as the owning user with `sudo -E goat …`. Bare `sudo` resets `$HOME`, so it probes `/root/.goat` and reports a fresh missing profile. Do NOT re-init: the profile is there. |
| `E_BUNDLE_INVALID` | Bundle format, signature, or expiry verification failed at `goat profile init`. | 3 | Read the `help:` line — it distinguishes the three. Malformed CBOR means a bad download. A CA this machine does not trust means `goat ca add <root.pem>` (goat compiles in no root; `goat ca ls` shows what is trusted). Expiry means re-issue via operator onboarding. |
| `E_OFF_MESH` | The local mesh client reports no connected tunnel. | 5 | Inspect `netbird status -d` or `goat client diagnostics`; if already enrolled, run `goat heal` and rerun `goat doctor`. A reachable router TCP port alone does not prove mesh enrollment. |
| `E_CLOCK_SKEW` | The device clock differs from the configured management server's HTTPS Date by more than 60 seconds. | 6 | Synchronize the device clock and rerun `goat doctor`. |
| `E_ROUTER_UNREACHABLE` | The configured router TCP path or Zenoh session timed out or could not be reached. | 5 | Check tunnel state, DNS, route, and router service. Compare from another enrolled peer before changing enrollment. |
| `E_CERT_EXPIRED` | The local mTLS certificate is outside its validity interval. | 6 | Run `goat profile show`. Obtain a fresh issued bundle and run `goat profile rotate <new-bundle.cbor>`. |
| `E_DOCTOR_INCONCLUSIVE` | Doctor observed a local TLS/configuration failure or session rejection without enough evidence to identify one cause. | 1 | Follow the detailed hint in the doctor step; if the local certificate is valid, provide the step output to the goatnet operator for router admission diagnosis. |
| `E_PORTAL_UNREACHABLE` | Portal REST API not reachable for network reasons (DNS / TCP / TLS). | 4 | Check the portal host's mesh reachability. If reachable from another peer, the issue is local — `goat doctor --all` walks the full chain. |
| `E_PORTAL_BAD_RESPONSE` | The portal answered (2xx) but the body did not deserialize into the shape this `goat` build expects — a response-contract mismatch, not an unreachable portal. Distinct from `E_PORTAL_UNREACHABLE` so a healthy portal is never misdiagnosed as "down". | 4 | Almost always a portal/CLI version skew. Update `goat` (re-install from `get.<site>.*`; `goat doctor` flags if you're behind the served version). If you're already current, the portal deployed ahead of the CLI — report the endpoint + `goat --version`. |
| `E_PORTAL_NOT_FOUND` | The portal is up and answered HTTP 404 for the request path shown: what the command named (org, topic, schema, machine, person) is not registered there (#2087). | 7 | Check the name; `goat vendor ls` / `goat topic ls <org>/` list what exists; `goat context show` names the goatnet in use. |
| `E_PORTAL_RATE_LIMITED` | The portal is up and answered HTTP 429: this client is rate-limited. The hint carries the portal's `Retry-After` when sent. | 8 | Wait and retry; space out scripted calls. Retrying can succeed, which is why it has its own exit code. |
| `E_PORTAL_SERVER_ERROR` | The portal is up and answered HTTP 5xx for the request path shown: a fault on the portal's side. | 9 | Retry (after `Retry-After` if given); if it persists, a platform admin reads the portal's log on the management host. |
| `E_PORTAL_REFUSED` | The portal is up and answered a non-2xx status no command curates (400, 405, 410, 413, 422 …). | 4 | Usually a portal/CLI version skew: `goat doctor`, then update `goat`. |
| `E_TOKEN_INVALID` | Portal accepted the connection but rejected the Bearer token as invalid/expired (HTTP 401). | 4 | The token in `~/.goat/contexts/<name>/portal.token` may be expired or misissued. Re-run operator onboarding to get a new bundle, then `goat profile rotate <new-bundle.cbor>`. |
| `E_PORTAL_FORBIDDEN` | Portal returned HTTP 403 to the doctor API probe. The token was accepted but the identity lacks access. | 4 | Check the active context and request the relevant access grant from the goatnet operator. Rotating the same identity's token will not grant access. |
| `E_NOT_ADMIN` | An operator-only `goat admin` action was attempted without admin authority. Either the active profile carries no operator credentials at all (refused client-side, before anything is sent), or the portal / NetBird mgmt API returned HTTP 403 (valid credential, not authorized — a mutation 403 means nothing changed). Distinct from `E_TOKEN_INVALID` (401: bad/expired credential). | 4 | Confirm you're on your operator profile (`goat context use <name>`) and have sourced your operator environment (e.g. `GOAT_OPERATOR_HANDLE`, the NetBird admin token). If you still can't, your role isn't authorized — contact your goat administrator; re-onboarding the same identity won't grant it. `goat admin` is inert for non-admins by design. |
| `E_SLOT_SCOPE` | The portal refused a write under a slot (HTTP 403 `scope mismatch`): the topic key's first segment is not this profile's slot, and this profile is not the recorded custodian of that machine. Nothing was changed. | 4 | `goat profile show` prints this profile's slot as its publish anchor. For a machine you enrolled, use your own profile on a portal with custodian authority, or the machine's bundle as a second context (`goat profile init <machine .cbor> --context <machine>`). Otherwise ask the slot's owner or custodian. An operator key is not the fix. |
| `E_TOPIC_CONFLICT` | The portal refused `goat topic create <topic>` with HTTP 409 and server code `exists`. Active and retired topics both reserve their keys. | 1 | Inspect the active topic with the command printed in the error. Choose a different key if the topic is retired. |
| `E_MACHINE_UNRESOLVED` | A `goat machine` verb was given a handle or slot anchor that is not exactly one enrolled machine this profile can see (no match, or a handle under more than one custodian). Nothing was changed. | 1 | `goat machine ls` shows handle, custodian and anchor; pass the 32-hex anchor when the handle is ambiguous. |
| `E_MESH_PEER_UNRESOLVED` | The machine is enrolled but no NetBird peer carries its name (`machine-<handle>-<host>`, or `<handle>` when renamed by hand), or several do. Nothing was changed. | 1 | `goat admin peer ls` to find the peer; `goat machine mesh-key <machine>` when it never joined; rename a drifted peer back to `<handle>` or cut a stale duplicate with `goat admin peer cut <peer-id>`. |
| `E_NETBIRD_FAILED` | A NetBird management API call failed for a reason other than authorization (403 is `E_NOT_ADMIN`): token rejected (401), server unreachable, an unexpected status, or a peer record missing a setting the update must send back. Nothing was changed. | 4 | Export a current admin token as `<CONTEXT>_NB_API_TOKEN` (or `GOAT_NB_API_TOKEN`); `goat admin peer ls` proves URL and token; retry once the server answers. |
| `E_ACL_DECLARATION_MISSING` | `goat acl test` or `goat warrant` found no ACL declaration: no `--declaration`, no `GOAT_ACL_DECLARATION_DIR`, none in the active context, and no checkout carrying one. goat compiles in no deployment's declaration. | 1 | Pass `--declaration <dir>`, export `GOAT_ACL_DECLARATION_DIR`, set `acl_declaration_dir` in the context's profile.toml, run `goat context refresh` against a goatnet that serves `get.<site>/acl/`, or run inside a checkout carrying `ops/ansible/netbird_acl_*.yml`. |
| `E_CARRIAGE_EXPIRED` | `goat carriage extend` or `goat pod rules extend` named a carriage rule that has passed its end date and is archived (ADR 1251). Nothing was changed. | 1 | `goat carriage reactivate <rule>` inside the reactivation window, or `goat pod rules reactivate <rule>` on a cut-off pod. |
| `E_CARRIAGE_WINDOW_PASSED` | A reactivation named a rule that expired longer ago than the goatnet's reactivation window (six months by default). Nothing was changed. | 1 | Grant a new rule: `goat carriage allow <source> --pod <pod> --until <time> --reason "…"`. |
| `E_CARRIAGE_TOO_LONG` | A named, temporary or local carriage rule's end date is missing or later than the longest rule length (90 days by default; a goatnet or pod setting). Nothing was changed. | 1 | Pass an earlier `--until`; extend the rule when it nears its end. |
| `E_CARRIAGE_NOT_AUTHORIZED` | The portal or pod refused a carriage change from this identity (HTTP 403): not the custodian, rule owner, org lead or operator the change needs, or not a pod's named local authority. Nothing was changed. | 1 | Use the context holding the right credential, or ask the custodian, rule owner or org lead. |
| `E_CARRIAGE_END_INVALID` | A carriage rule's end date is already past by the server's clock, or was set on an org rule or an exclusion (a ratified local revoke), which have none. Nothing was changed. | 1 | Pass a later `--until`; to stop an org's pods carrying one source, `goat carriage opt-out <source>`; the source's custodian lifts an exclusion with `goat carriage revoke <exclusion>`. |
| `E_CARRIAGE_STATE_CONFLICT` | HTTP 409: the rule or local rule is not in the state the change needs (not archived, already reactivated, not proposed, already ratified or lapsed, org mismatch, source revoked, ledger conflict). Nothing was changed. | 1 | `goat carriage ls --state archived`, `goat carriage pending --state all`, `goat carriage pod ls`. |
| `E_CARRIAGE_UNKNOWN` | HTTP 404 on a carriage change: no such rule or local rule, the pod is not registered for carriage, or a slot is not a live enrolled identity. Nothing was changed. | 1 | `goat carriage ls`, `goat carriage pod ls`, `goat carriage pod add <pod-slot> --org <org>`, `goat machine ls`. |
| `E_POD_NOT_NAMED` | `goat pod` was given no pod URL (or one without `https://`), or no pod slot for an https URL. Nothing was sent. | 2 | Pass `--pod https://<pod>:<port>` and `--pod-slot <slot>`, or set `pod_endpoint` and `pod_slot` in the context's profile.toml. |
| `E_DECOY_SEED_MISSING` | `goat decoy check` found `GOAT_DECOY_SEED` unset or shorter than 32 characters, so no decoy can be recognized. Nothing was checked. | 2 | Resolve the goatnet's decoy seed from its secret store into `GOAT_DECOY_SEED` for the one command and run `goat decoy check` again. The seed is never an argument. |
| `E_PASSKEY_NEEDS_PASSWORD` | `goat admin onboard` read a manifest whose `ory_site.credentials` asks for a passkey with `password: false`, on a goatnet whose context does not say `ory_kratos_passwordless = "true"`. The command mints no recovery code, so the person would have no first sign-in. Nothing was created. | 2 | Set `ory_site.credentials.password: true` as well. The person signs in with the password and adds the passkey on the settings page after the first sign-in. On a goatnet that signs in with passkeys alone, run `goat context refresh` first. |
| `E_POD_UNREACHABLE` | The pod API did not answer, or its certificate was refused: it must chain to the context's CA roots and carry CN `<pod-slot>` or `<pod-slot>.g<N>`. | 1 | Check the URL and reach; check `--pod-slot`; use the goatnet's context. |
| `E_POD_NOT_SIGNED_IN` | The pod answered 401 `not_signed_in`: no client certificate it accepts. Nothing was changed. | 1 | Use the context holding this goatnet's certificate, over `https://`. |
| `E_POD_REFUSED` | The pod refused the request for a reason no narrower code names (`invalid_request`); its message and fix are shown. Nothing was changed. | 1 | Follow the pod's message; `goat pod status` shows its limits. |
| `E_RECIPIENT_KEY_UNPUBLISHED` | `goat access key` found no public leaf cert for the anchor in the portal's recipient-cert store (HTTP 404), so sealed data cannot be wrapped to it. goat matches this from the error's text; there is no `GoatError` variant. | 1 | Check the anchor with `goat access key --anchor <anchor>`. A leaf minted before the store existed is published by an in-place re-issue: `goat admin rotate <anchor>` (ADR 1044), then install the new cert and key on the peer. |

## Exit codes (summary)

| Code | Meaning |
|---|---|
| `0` | success |
| `1` | generic / unclassified |
| `2` | usage error (clap default) |
| `3` | profile missing or invalid |
| `4` | portal API unreachable, token rejected, or the portal refused the request (`E_PORTAL_REFUSED`) |
| `5` | Zenoh mesh / router unreachable |
| `6` | cert validity or clock failure |
| `7` | the portal answered HTTP 404: not registered (`E_PORTAL_NOT_FOUND`) |
| `8` | the portal answered HTTP 429: rate-limited, retry later (`E_PORTAL_RATE_LIMITED`) |
| `9` | the portal answered HTTP 5xx: a fault on its side (`E_PORTAL_SERVER_ERROR`) |
| `124` | timed out under `timeout(1)`; goat-cli itself never returns it |
| `130` | SIGINT |

See `docs/design/goat-cli.md` §Error UX for the full rendering shape
(`error: <summary>` / `  help: <next-step>` / `  code: <code>`).

Topic creation, catalog operations, and schema commands add `api-code:` when the
portal sends a code. Structured validation
adds one `field: <field> (<code>): <message>` line per violation. Bulk import field
names use zero-based row paths such as `topics.0.format`. A supplied recovery action
appears on a `recovery-action:` line. The identifiers in these lines are
locale-independent. On a portal-side fault, share the `request-id:` value with a
platform admin so they can find the corresponding request in portal logs.
