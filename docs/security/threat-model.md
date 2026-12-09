# Threat model

One section per trust boundary: where one party stops trusting another. Each threat row names the control that stops it and the test that proves the control, by repository path. A cell that starts with `designed` or `not built` says that control or test does not exist yet. The Coverage tables at the end place every pinned component (`ops/pins/fleet-pins.yaml`) and every hop group of [validated-encryption-every-hop.md](../design/validated-encryption-every-hop.md) §8.2 in its sections. `ops/ci/check-threat-model.py` keeps both in step with the code ([ADR 1312](../adr/1312-one-threat-model-with-a-row-for-every-component-and-hop-and-ci-refuses-one-without.md)). A vulnerability enters this document only after its advisory is published ([SECURITY.md](../../SECURITY.md)).

## Offline CA and PIV ceremony
Key: `ca`

The offline certificate authority, the ceremony that operates it, and sign-in with a PIV card issued by a national PKI. Every certificate a goatnet trusts chains to the authority, so anyone who can make it sign can impersonate any machine or person. A card sign-in is trusted only as far as the card's PKI profile allows ([ADR 1209](../adr/1209-card-sign-in-is-per-sovereign-pki-profile.md)).

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-ca-1 | The authority's private key is copied off the device that holds it, and the copy signs certificates. | The production backend generates the key inside YubiKey PIV slot 9c, which cannot export it; every signature needs a touch on the key, and the PIN once per session (`PINPolicyOnce`, `TouchPolicyAlways`, `ops/enrollment/ca/yubikey_ca.go:308-312`). | `ops/enrollment/ca/yubikey_ca_hardware_test.go` generates a key on a YubiKey and signs with it; it runs only with a YubiKey attached and `GOAT_YUBIKEY_TEST_PIN` set, so CI skips it. `ops/enrollment/ca/yubikey_ca_test.go` (card selection, CA id and PIN required) runs in CI (`.github/workflows/enrollment.yml`). |
| TM-ca-2 | Someone with a copy of the repository and the authority's key file, but no identity it is encrypted to, signs with the file-held key. | The file backend keeps the key age-encrypted to the ceremony's recipients and writes it with mode 0600 (`ops/enrollment/ca/age_ca.go:86`). | `ops/enrollment/ca/age_ca_test.go` (`TestNewAgeSignerWrongIdentity`, `TestNewAgeSignerMissingIdentities`) |
| TM-ca-3 | The authority's file-held key is encrypted to one person's identity and is lost with it, so the authority can never sign again. | `ca-init` refuses fewer than two age recipients before it writes anything (`checkRecipientFloor`, called at `ops/enrollment/cmd/ca-init/main.go:161`), and `parseRecipients` refuses a repeated recipient (called at `:154`, refused at `:416-417`); `ca-init --verify` counts the recipients of an existing key (`ops/enrollment/cmd/ca-init/verify.go`). | `ops/enrollment/cmd/ca-init/recipient_floor_test.go` (`TestDevModeRefusesASingleRecipient`, `TestDevModeRefusesDuplicateRecipientsBeforeWriting`, `TestVerifyFlagsASingleRecipientKey`) |
| TM-ca-4 | A second run of the ceremony overwrites an existing authority key file, its published public key or the key in the card's slot 9c, and certificates issued under the old key stop verifying. | The key file is created exclusively and the write fails when the file exists (`ops/enrollment/ca/age_ca.go:86`); `ca-init` refuses to overwrite a public key (`ops/enrollment/cmd/ca-init/identity.go:40`); `--intermediate-only` adds an intermediate under the existing root without touching it (`ops/enrollment/cmd/ca-init/main.go:91`). For the card, designed, not built: key generation refuses when slot 9c already holds a key unless a flag is given; today `YubikeyGenerate` overwrites the slot (`ops/enrollment/ca/yubikey_ca.go:268-269`, `:274`). | `ops/enrollment/ca/age_ca_test.go` (`TestGenerateAndWriteRejectsExisting`); `ops/enrollment/cmd/ca-init/identity_test.go` (`TestWritePublicKeyNeverOverwrites`); the slot 9c refusal: not built |
| TM-ca-5 | A certificate the authority issued is used to issue further certificates. | Leaf certificates carry `IsCA` false (`ops/enrollment/x509ca/issue.go:134-135`, `ops/enrollment/x509ca/intermediate.go:198-199`); the root and the intermediate carry a path length of zero (`ops/enrollment/x509ca/root.go:87-88`, `ops/enrollment/x509ca/intermediate.go:101-102`). | `ops/enrollment/x509ca/issue_test.go` (`TestIssueCert_Happy`: the leaf is not a CA); `ops/enrollment/x509ca/root_test.go` (`TestGenerateRootCert_Defaults`: path length zero); both run in CI (`.github/workflows/enrollment.yml`) |
| TM-ca-6 | A person signs in with no card, with a card from a PKI that is not enabled, or with a card whose certificate carries no identifier for its profile. | The card proxy refuses unless the client certificate verifies against the loaded issuing CAs, its issuer matches an enabled `live` profile, and the profile yields an identifier (`ops/ansible/roles/icam-mtls-proxy/templates/nginx.conf.j2:24-30`); a `sketch` profile fails the render (`ops/ansible/filter_plugins/sovereign_pki.py`); profiles come from `ops/identity/sovereign-pkis.yaml`. | `ops/identity/test_sovereign_pkis.py` runs the generated maps in a real nginx with mutual TLS (`test_card_from_an_unlisted_issuer_is_refused`, `test_no_card_is_refused`, `test_us_dod_card_whose_upn_is_not_an_edipi_is_refused`); `ops/ansible/roles/icam-mtls-proxy/test_render.py` (`test_a_sketch_profile_in_the_list_fails_the_render`); CI `.github/workflows/sovereign-pki-registry.yml` |
| TM-ca-7 | A client sends its own identity headers so the sign-in service takes it for someone else. | The card proxy sets `X-Remote-User`, `X-Remote-Pki` and `X-Remote-Email` from the verified certificate, replacing any header of that name the client sent (`ops/ansible/roles/icam-mtls-proxy/templates/nginx.conf.j2:34-36`). | `ops/ansible/roles/icam-mtls-proxy/test_render.py` (`test_nginx_conf_carries_the_registry_maps_and_the_two_headers` checks the rendered `X-Remote-User` and `X-Remote-Pki` lines) |
| TM-ca-8 | Two PKIs issue the same identifier and the two card holders resolve to one person. | The identity a card yields is `<pki>:<identifier>`, never the bare identifier ([ADR 1209](../adr/1209-card-sign-in-is-per-sovereign-pki-profile.md) decision 3). The generated nginx maps build it, and yield nothing when either part is missing (`ops/identity/sovereign_pkis.py:291-295`, `nginx_maps`); the proxy sets the headers from them (`ops/ansible/roles/icam-mtls-proxy/templates/nginx.conf.j2:34-35`). | `ops/identity/test_sovereign_pkis.py` (`test_us_dod_card_resolves_to_pki_colon_edipi`, `test_est_id_card_resolves_from_the_subject_cn`) |

## Relay or edge node under partition
Key: `edge`

Relays and edge nodes sit on networks goat does not control and keep serving while cut off from the rest of their goatnet. A node that is captured, or that is cut off, must not be able to speak for the goatnet.

The rows below cover a peer cut off from NetBird management: what it keeps, what it refuses, and how long it trusts what it kept ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)). The controls are built in the NetBird fork `USAREUR-AF/netbird`, which `goat-client` takes through its `go.mod` replace; the tests are cited as files in the fork at commit `fc07e8b27d`. Map signing, revocations, membership certificates and the root document (TM-edge-2, TM-edge-4 to TM-edge-8) work only where management has `GoatMapSigning` configured and the client holds a trust file; no goatcore role sets either yet, so these controls are built in the fork and not yet configured by goatcore.

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-edge-1 | A device that restarts while management is unreachable cannot rejoin, so a site that loses its uplink loses every device that reboots. | The client writes the last network map it received after an authenticated login or sync and, when the login fails for any reason other than management refusing the peer, starts from it, reaching known peers on their last direct endpoint; a client with a usable cached map gives management one 3 s dial ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K3a). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/netns_harness_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/netns_harness_test.go) (`TestNetns_RestartFromCachedMap`: two peers in separate network namespaces, management and signal unreachable, one restarts from its cache and the overlay ping works again); [client/internal/engine_mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/engine_mapcache_test.go) (`TestEngine_StartFromCachedMap`); [client/embed/cached_start_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/embed/cached_start_test.go) (`TestStartFromCachedMapIsQuick`) |
| TM-edge-2 | Someone with local root edits the cached map to add a peer or widen a firewall rule, and the change survives a restart. | Management signs every map as one envelope (map, peer key, goatnet ID, serial, signing key ID, issue time); the cache holds the envelope and its signature and is verified again at every load. A client holding a trust file refuses every unsigned map, cached or fresh, and deletes a cached map that does not verify ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K7, K3b). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/mapcache/mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/mapcache/mapcache_test.go) (`TestSignedCacheVerifiesAtLoad`); [shared/management/mapsign/mapsign_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/shared/management/mapsign/mapsign_test.go) (`TestVerifyRefusals`: unsigned, untrusted key, envelope edited after signing) |
| TM-edge-3 | A stolen disk or another local user reads the cached map and learns peer keys, overlay addresses, last real endpoints and routes. | The cache is written atomically beside the client's state file, owner root, mode 0600; the WireGuard private key stays in `config.json` only. Disk encryption at rest covers a stolen disk ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) §4, §5). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/mapcache/mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/mapcache/mapcache_test.go) (`TestSaveLoadRoundTrip` asserts mode 0600) |
| TM-edge-4 | A map issued to another peer or another goatnet, or an old signed map, is offered to a peer to bring back a path that has since been removed. | The signed envelope names the peer key and goatnet ID it was issued for, and its issue time must be within the maximum age; a map that fails either is refused ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K7, §3). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [shared/management/mapsign/mapsign_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/shared/management/mapsign/mapsign_test.go) (`TestVerifyRefusals`: another peer, another goatnet); [client/internal/engine_mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/engine_mapcache_test.go) (`TestEngine_NetworkMapFromSync`: a map signed longer ago than the maximum age is refused) |
| TM-edge-5 | A node cut off for a long time keeps acting on an old authorization, or its clock is set back so an old map looks fresh. | A map is trusted for at most `map_max_age` after it was received (default 72 h, allowed 1 h to 30 days, out of range refused). Within one boot the age is measured on the boot clock, which wall-clock steps do not move; after a reboot a system clock earlier than the receive time is refused. Past the bound the client does not start from the map, and a running engine removes every remote peer until a fresh verified map arrives ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) §3, A3). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/mapcache/mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/mapcache/mapcache_test.go) (`TestMapOlderThanBoundIsRefusedAndDeleted`, `TestAgeOnBootClockIgnoresWallClockSteps`, `TestAgeAcrossRebootUsesSystemClockAndRefusesNegative`); [client/internal/engine_mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/engine_mapcache_test.go) (`TestEngine_SignedMaps`, step 5: the running engine removes its peers past the bound, a fresh map restores them) |
| TM-edge-6 | A peer revoked elsewhere stays reachable on an island that cannot reach management. | A revocation names the peer's WireGuard key, is signed by a map signer and never expires. The client writes it to disk before acting, removes the peer, refuses any later map that still lists the key, and forwards the revocation once over the overlay to every connected peer; management also sends its list with every sync ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K4, A4). Designed, not built: issuing revocations from management's ledger, and the warrant rule that opens the overlay port between a goatnet's peer groups (USAREUR-AF/goatcore#1476); without that rule a goatnet whose policy is not all-to-all gets revocations from management only. | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/netns_harness_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/netns_harness_test.go) (`TestNetns_RevocationFloods`: a peer that cannot reach management receives the revocation from another peer, removes the revoked peer, and still leaves it out after a restart from its cache); [shared/management/goatrevoke/goatrevoke_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/shared/management/goatrevoke/goatrevoke_test.go) (`TestRevokedIsAbsorbing`, `TestStoreIsDurableAndDeduplicates`) |
| TM-edge-7 | A peer whose authorization has lapsed while it was cut off keeps being accepted by peers that are still current. | Management issues each peer a short membership certificate, signed by the map signer, and peers exchange them. The window is management's `MembershipWindow` setting (ADR 1273 recommends 30 min); when it is unset, management issues no certificates and this control is off. Two certificates agree when their issue times are within the window of each other, compared with each other and not with the receiver's clock; a peer whose certificate disagrees, or that has none after twice the window, is removed, and accepted again when an agreeing certificate arrives. Certificates are kept on disk, so a restart from the cache checks them before management returns ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K1, K2). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [client/internal/netns_harness_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/netns_harness_test.go) (`TestNetns_MembershipCertificates`: a peer that loses management is refused once its certificate falls a window behind, re-admitted when it returns, and peers cut off together keep accepting each other for three windows); [shared/management/goatmember/goatmember_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/shared/management/goatmember/goatmember_test.go) (`TestVerifyAndAgree`) |
| TM-edge-8 | A forged or replaced root document, delivered by management or placed as a file, changes which keys may sign maps for a goatnet. | The root document is signed by the goatnet root key (Ed25519). A newer document replaces the held one only with the same goatnet ID, a higher version, and a signature by the successor signer the held document names, so the carrier carries no trust ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md) K6). Designed, not built: delivery from a peer, the first root document in the enrollment bundle, and signing with a hardware-held root key (the issuer tool reads a key file). | In the fork ([ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)): [shared/management/goatroot/goatroot_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/shared/management/goatroot/goatroot_test.go) (`TestFirstDocument`, `TestSuccessorRules`, `TestFormatRules`); [client/internal/engine_mapcache_test.go](https://github.com/USAREUR-AF/netbird/blob/fc07e8b27dfa0a575a63b7c3d5fc800b1872bc1f/client/internal/engine_mapcache_test.go) (`TestEngine_RootDocument`) |

## Active-active Postgres state
Key: `state`

Every site writes its own copy of the replicated databases, and Spock applies each site's writes at every other site. A site that is broken into can write rows that every other site applies.

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-state-1 | While replication between two sites is cut, an ordinary later write at one site to a row revoked at the other wins the merge after the sites reconnect, and the revocation is undone at both. | Every revocation is captured from the service's own write into an insert-only, replicated ledger, `goat_revocations`, and triggers that fire for local writes and for Spock apply alike force the revoked value back and drop a write that would restore a deleted peer, key or identity ([ADR 1193](../adr/1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md) decisions 1 to 3; `ops/postgres/spock/revocation-guard/netbird.sql`, `ops/postgres/spock/revocation-guard/kratos.sql`). | `ops/postgres/spock/tests/partition-revoke/run.sh`, CI job `partition-revoke` in `.github/workflows/postgres-spock.yml`: without the guard it asserts that the later write undoes the revocation; with the guard, every revocation survives at both sites |
| TM-state-2 | A site whose clock runs behind orders an older reinstatement after a newer revocation made elsewhere, and the subject comes back. | A subject is revoked while any revoke event for it is not named in the `cancels` set of a reinstatement; time and arrival order never enter the decision, and a reinstatement cancels only the revoke events visible where it was made ([ADR 1193](../adr/1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md) decisions 1 and 5; `goat_revoked()` in `ops/postgres/spock/revocation-guard/netbird.sql`, `ops/postgres/spock/revocation-guard/kratos.sql`). | `ops/postgres/spock/tests/partition-revoke/run.sh` (user `u-skew`: a revoke stamped before the reinstatement by the clock, and not named by it, still leaves the user blocked at both sites) |
| TM-state-3 | A revoked person keeps a live session at another site, because sessions are not replicated. | A ledger row landing at a site re-applies the revocation there and deletes that site's Kratos sessions for the identity ([ADR 1193](../adr/1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md) decision 4; `ops/postgres/spock/revocation-guard/kratos.sql:322-328`). | `ops/postgres/spock/tests/partition-revoke/run.sh` (one session per site before the cut; none at either site after); `ops/postgres/spock/tests/revoke-identity-role/run.sh` (one call sets the identity inactive and ends its sessions) |
| TM-state-4 | A writer at one site rewrites or deletes ledger rows to erase a revocation, locally or through replication. | A trigger refuses every update and delete on `goat_revocations` and is enabled for Spock apply as well as for local writes, so a replicated rewrite is refused at every receiving site (`ops/postgres/spock/revocation-guard/kratos.sql:181-183`, `ops/postgres/spock/revocation-guard/netbird.sql:263-265`). | `ops/postgres/spock/tests/revocation-rollout/test_rollout.py` (an update and a delete in replica mode are refused and the history is unchanged); `ops/postgres/spock/tests/partition-revoke/run.sh` (the ledger refuses deletes) |
| TM-state-5 | A site that is not the hub, or a writer at one, grants an identity PLATFORM-ADMIN, and every site applies the grant. | A trigger on `identities`, enabled for Spock apply as well as for local writes, drops PLATFORM-ADMIN from any grant not made at the hub, keeps the other groups, and logs the refusal in `goat_ceiling_refused`; the hub is the node whose name is exactly the name in the installer-only table `goat_hub_site`, or that name with `_<database>` ([ADR 1205](../adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D10; `ops/postgres/spock/hub-authority/kratos.sql:274-276`, `:64`, `:79`, `:184`). A refusal raises `SpockCeilingRefused` (`ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml`). | `ops/postgres/spock/tests/hub-authority/unit.sh` (exact-name hub check; a node whose name only starts with the hub's is refused); `ops/postgres/spock/tests/partition-harness/scenarios/kratos-c2-platform-admin-grant-hub-only.sh` (a site with its guards disabled grants PLATFORM-ADMIN; the hub applies the rows without the group and logs each); `ops/compose/goat-obs/prometheus/tests/spock-ceiling-refused.test.yml`; `tests/test_spock_ceiling_alert_at_obs.py` |

## Build, CI and dependency supply chain
Key: `supply`

Every binary, image and release archive a goatnet runs is built in CI from this repository and its dependencies, then pinned by digest and verified before use. A change to any of these inputs reaches every goatnet that takes the release.

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-supply-1 | A workflow references an action by a tag or branch that its publisher later moves, so a reviewed workflow runs code nobody reviewed. | Every external action is referenced by its full commit SHA with the version in a trailing comment; `.github/dependabot.yml` moves the SHA and the comment together ([ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) decision 1; rule W1 in [ci-discipline.md](../design/ci-discipline.md#rules-for-writing-a-workflow)). | not built: no check refuses an action referenced by a tag ([ci-discipline.md](../design/ci-discipline.md#rules-for-writing-a-workflow)); a Scorecard run in CI is not built ([openssf-scorecard.md](../design/openssf-scorecard.md)) |
| TM-supply-2 | A step in a workflow uses a write scope of the workflow's token that its job does not need, and writes to the repository, its packages or its releases. | Every workflow declares top-level `permissions` defaulting to `contents: read`, and a write scope is declared only on the job that needs it (ADR 1246 decision 2; rules W2 and W3). A job that calls a reusable workflow must grant every scope the called workflow asks for (`ops/ci/check-reusable-workflow-permissions.py`). | `ops/ci/check-reusable-workflow-permissions.py --self-test` and the check itself run in CI (`.github/workflows/coupled-fact-guards.yml`); W2 and W3 themselves: not built, no check refuses a workflow that breaks them |
| TM-supply-3 | A pull request's author gets their code run by a `pull_request_target` workflow, which holds the base repository's token and secrets. | Under `pull_request_target` a checkout never takes the pull request's head, and the pull request's code is never built or run ([ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) decision 3; rule W4). `.github/workflows/leak-gate.yml`, `.github/workflows/agent-references.yml` and `.github/workflows/contributor-trust.yml` check out the base and read the head only as data. | not built: no check refuses a `pull_request_target` checkout of an event `ref` ([ci-discipline.md](../design/ci-discipline.md#rules-for-writing-a-workflow)) |
| TM-supply-4 | A commit that its named author did not sign reaches `main`. | An organization ruleset, `signed-and-verified-commits`, requires signatures on the default branch of every repository, with no bypass actors, and requires the organization's `verified-commits.yml` workflow to pass on every pull request; that workflow fails when any commit is not verified by GitHub ([ADR 1226](../adr/1226-every-commit-in-a-pull-request-is-signed-and-verified.md)). | not built: no test of `verified-commits.yml` in this repository or in the organization's `.github` repository |
| TM-supply-5 | A release asset is replaced on the release page or on a download surface, and `goat update` or `goatbuilder update` installs it. | The release job signs `SHA256SUMS` and each asset keylessly, writes SLSA provenance, and verifies every signature and attestation before the release is published (`.github/workflows/_release-binary.yml:485-576`). `goat update` checks the signature over `SHA256SUMS` against the one identity the release workflow carries on that version's tag, and refuses when cosign is absent unless `--allow-unsigned` is given (`crates/goat-cli/src/cmd/update.rs:574`; the refusal at `:357-370`). `goatbuilder update` refuses a binary whose digest `SHA256SUMS` does not list, and always checks the signature (`crates/goatbuilder/src/update.rs:300-320`). | `crates/goat-cli/src/cmd/update.rs` (`the_identity_is_the_release_workflow_on_the_versions_tag`, `a_release_version_is_three_numbers_and_nothing_else`); `crates/goatbuilder/tests/update.rs` (`a_checksum_mismatch_is_refused_and_the_binary_is_intact`, `a_sha256_that_sha256sums_contradicts_is_refused`, `a_verified_signature_installs_and_a_refused_one_does_not`) |
| TM-supply-6 | A release signed by another repository's workflow is accepted as goatbuilder's own, or a goatbuilder binary built from an unreleased branch vouches for itself. | `goatbuilder update` trusts the signers declared in `RELEASE_SIGNERS`, then the checkout's configured release source as an addition, and never its own build provenance (`crates/goatbuilder/src/update.rs:456`, `:485`; [ADR 1252](../adr/1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md)). | `crates/goatbuilder/tests/update.rs` (`a_release_by_a_declared_signer_installs_outside_any_checkout`, `a_release_by_no_trusted_signer_names_each_signer_it_was_checked_against`) |
| TM-supply-7 | An upstream image tag is moved to a different build after review, so a deploy or a rebuild runs an image nobody reviewed. | Images are pinned by digest ([ADR 0703](../adr/0703-pinned-digests-and-pin-regression-ci.md)): `ops/ci/check-no-floating-image-pins.sh` refuses a hand-authored group_vars pin without a digest, and `ops/ci/check-image-refs-pinned.py` refuses one in role defaults, compose files and `FROM` lines; `ops/ci/floating-image-pins.allow` lists the references that floated when the check landed and only shrinks. | `ops/ci/check-no-floating-image-pins.sh --self-test` and `ops/ci/test_image_refs_assembled.py`, run in CI (`.github/workflows/coupled-fact-guards.yml`) |
| TM-supply-8 | A dependency with a published advisory ships in a release. | Six of the fifteen Rust lock files are audited on each pull request that changes a Rust manifest and weekly: `Cargo.lock`, `crates/Cargo.lock`, `ops/grant-crypto/sdk/Cargo.lock`, `ops/grant-crypto/keyd/Cargo.lock`, `ops/federation/republisher/Cargo.lock` and `ops/provenance/Cargo.lock` (`.github/workflows/rust-audit.yml`). An advisory that has no fix or does not apply is recorded with its reason in the `osv-scanner.toml` beside that lock file (ADR 1246 decision 4). Not built for the other nine: `crates/goatbuilder/fuzz`, `goat-relay-protocol/fuzz`, `ops/consistency/rust`, `ops/consistency/rust/goat-consistency/fuzz`, `ops/relay-auth-probe`, `ops/zenoh-ingress-gateway`, `ops/zenoh/pqc-image/bench`, `ops/zenoh/pqc-image/fips-probe` and `ops/zenoh/prov-bench` have no audit row. | `.github/workflows/rust-audit.yml` runs `cargo audit` on each of the six; the check has no test of its own |

## Federation partner
Key: `fed`

A partner's goatnet exchanges data with this one through the federation edge. The partner is trusted only for what it is admitted to send and receive.

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-fed-1 | A party outside a release set's audience reads that set's data off the fabric, where the routers carry it to everyone subscribed. | Each message is sealed with AES-256-GCM under one data key per release set and generation, and that key is wrapped only to the public key of each audience member; the routers carry ciphertext ([ADR 1094](../adr/1094-grant-keyed-payload-encryption.md) decisions 1 and 2; `ops/grant-crypto/sdk/core/src/service.rs:241`, `:305`). | `ops/grant-crypto/keyd/tests/data_path.rs` (`data_stream_is_readable_by_a_member_and_denied_to_an_outsider_over_the_wire`); `ops/grant-crypto/envelope/envelope_test.go` (`TestBundleMembersUnwrapOnlyTheirOwn`); CI `.github/workflows/grant-crypto.yml` |
| TM-fed-2 | A partner removed from a release set keeps reading what is published to it afterwards. | Removal is rotation: the key service publishes a new generation, wrapped to the remaining members only, when a release set's resolved audience changes (`ops/grant-crypto/keyd/src/daemon.rs`; ADR 1094 decision 4). Each message carries its generation, and the generation is authenticated with the ciphertext. | `ops/grant-crypto/sdk/core/src/service.rs` (`generation_increments_and_revocation_readmission_track`: the removed member cannot unwrap the next generation); `ops/grant-crypto/keyd/src/daemon.rs` (`rotates_only_when_the_audience_changes`); `ops/grant-crypto/envelope/envelope_test.go` (`TestGenerationIsAuthenticated`) |
| TM-fed-3 | Someone publishes a key bundle of their own on a release set's key topic, so publishers seal under a data key they chose. | `goat pub --sealed` and `goat sub --open` use only bundles whose signer chains to the trust root and names the key service, and drop every other bundle (`crates/goat-cli/src/cmd/sealed.rs:210-252`); the key service adopts no stored bundle from another root or another set (`ops/grant-crypto/keyd/src/signer.rs`); a bundle whose signature does not verify is refused (`ops/grant-crypto/envelope/sign.go:96`). | `ops/grant-crypto/keyd/src/signer.rs` (`a_bundle_from_another_root_another_set_or_garbage_is_refused`); `ops/grant-crypto/envelope/sign_test.go` (`TestBundleVerifyRejectsTampering`) |
| TM-fed-4 | A message or a wrapped key is altered in transit and the receiver accepts it. | The payload and each wrapped key are authenticated encryption; opening fails on any change (`ops/grant-crypto/envelope/envelope.go:189`). | `ops/grant-crypto/envelope/envelope_test.go` (`TestTamperCiphertextFails`, `TestUnwrapTamperedWrapFails`, `TestOpenWrongDEKFails`); `ops/grant-crypto/sdk/core/tests/pqc_roundtrip.rs` (`xwing_tampered_wrap_rejected`) |
| TM-fed-5 | Data released to one set of partners is forwarded to a partner outside it. | A producer marks data for a release set by publishing under that set's name in the key path, and federation forwarding is rendered per release set: the republisher carries the offered release sets under this goatnet's wire name and nothing wider than its release entries name; an empty release list, or an entry with nothing below its root, yields the whole wire name ([ADR 1027](../adr/1027-partner-release-set-governance.md); `crates/goat-federation/src/render.rs:1044`). | `crates/goat-federation/src/render.rs` (`the_release_set_reaches_the_republisher_unaltered`) |

## Front door, sign-in and admin consoles
Key: `front`

The front door takes requests from browsers and goat components. The sign-in services issue sessions and tokens, and the admin consoles change who may do what.

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-front-1 | On the hop from an admit door's sign-in (oauth2-proxy) to door-admit, a workload that is not that sign-in sends requests to door-admit, or a false door-admit receives the signed-in user's token. | Mutual TLS 1.3 with SPIFFE SVIDs from the site's SPIRE: door-admit admits only the sign-in's SPIFFE ID and the sign-in verifies door-admit's ID (`ops/ansible/roles/oauth2-proxy-surface/templates/oauth2-proxy-surface.env.j2`, switch `oauth2_proxy_surface_upstream_mtls`); the sign-in runs the FIPS build pinned by digest (`ops/pins/fleet-pins.yaml`, component `oauth2-proxy-surface-upstream-mtls`). | `ops/ansible/roles/oauth2-proxy-surface/tests/upstream-mtls-e2e-probe.sh` (no client certificate, a wrong SPIFFE ID either way, TLS 1.3 and group; record `docs/measurements/admit-door-upstream-mtls-2026-12/probe-record.txt`); `ops/ansible/tests/oauth2-proxy-upstream-mtls/test_upstream_mtls_render.py` |
| TM-front-3 | A client or a party on the path negotiates an older TLS version or a weaker cipher with the front door, and reads or alters the browser's traffic. | The front door's TLS options accept TLS 1.3 only, on both Traefik configuration paths (`ops/ansible/roles/traefik/templates/dynamic.yml.j2:17`, `ops/ansible/templates/traefik-acme/mgmt-dynamic.yml.j2:158`; [ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decision 1). The deployed image is upstream `traefik:v3.7.16` (`ops/ansible/roles/traefik/defaults/main.yml:12`, `ops/compose/mgmt-host/docker-compose.yml:406`), which also serves TLS 1.3 ChaCha20-Poly1305: Go takes no TLS 1.3 suite list (`mgmt-dynamic.yml.j2:153-156`). AES-GCM only on TLS 1.3 is the validated Traefik build's (`ops/traefik-fips`, `GODEBUG=fips140=only`), which is built and not deployed. | `ops/ansible/roles/traefik/tests/frontdoor-tls13-probe.sh` serves the rendered option sets from the Traefik image under test; record `docs/measurements/frontdoor-tls13-2026-12/probe-record.txt`: run A, upstream image, 10 passed, 0 failed, TLS 1.3 ChaCha20 accepted (front-4); run B, validated build (`--fips`), 10 passed, 0 failed, TLS 1.3 ChaCha20 refused |
| TM-front-4 | A signed-in user sends their own group header to a goat-built surface and is treated as a member of a group they are not in. | Behind its oauth2-proxy in reverse-proxy mode, a surface reads groups only from `X-Forwarded-Groups`, which oauth2-proxy replaces with the groups of the validated session (`ops/goat-id-console/internal/handlers/handlers.go:809`). `ops/ci/check-no-forgeable-authz-header.sh` fails the build when surface code reads `X-Auth-Request-Groups`, which oauth2-proxy passes through from the client. | `ops/goat-id-console/internal/handlers/selfservice_identity_test.go` (`TestSelfService_IgnoresForgeableIdentityHeaders`); the check runs in CI (`.github/workflows/group-permissions-parity.yml`) |
| TM-front-5 | A caller that is not the admin console's sign-in sidecar reaches the console and sends identity headers of its own. | The console takes identity headers only from a peer whose address resolves from `TRUSTED_PROXY_HOSTS`, which defaults to its sidecar `oauth2-proxy-id-console` (`ops/goat-id-console/internal/config/config.go:599`); a name that resolves outside the container's own networks, and the network gateways, are never trusted (`ops/goat-id-console/internal/handlers/trusted_proxy.go:162`). The console's port is published on the host's loopback only (`ops/ansible/roles/id-admin-console/templates/docker-compose.id-admin-console.yml.j2:105`). | `ops/goat-id-console/internal/handlers/trusted_proxy_test.go` (`TestActorFromHeaders_onlyFromTrustedProxy`, `TestActorFromHeaders_trustNoProxyFailsClosed`, `TestTrustedProxy_refusesAddressOutsideLocalNets`); CI `.github/workflows/goat-id-console-image.yml` (`go test -race`) |

## Mesh control plane
Key: `mesh`

NetBird management and the signal service decide which machine may reach which. A false entry here opens a network path.

| ID | Threat | Control | Test |
|---|---|---|---|

## Data fabric and the programs on it
Key: `fabric`

The data router carries every program's publications and queries, and workload identities (SPIRE) admit the programs to it.

| ID | Threat | Control | Test |
|---|---|---|---|

## Monitoring, logs and object storage
Key: `obs`

Metrics, alerts, logs and the audit archive leave each service for collectors inside the goatnet, and some leave the goatnet for outside paging and log services.

| ID | Threat | Control | Test |
|---|---|---|---|

## Coverage

### Components

| Component | Sections | Threats |
|---|---|---|
| `netbird-mgmt` | `mesh`, `state` | — |
| `postgres-spock` | `state` | — |
| `change-journal` | `state` | — |
| `hub-authority` | `state`, `front` | — |
| `signal-server` | `mesh`, `fed` | — |
| `admit-audit` | `front` | — |
| `mgmt-host-bootstrap` | `front` | — |
| `goat-fed-republisher` | `fed`, `fabric` | — |
| `ory-kratos` | `front` | — |
| `ory-hydra` | `front` | — |
| `spire` | `fabric` | — |
| `spire-agent` | `fabric` | — |
| `zenoh-router` | `fabric`, `fed` | — |
| `portal` | `front` | — |
| `consistency-health` | `fabric` | — |
| `consistency-console` | `fabric` | — |
| `id-admin-console` | `front` | — |
| `onboard-runner` | `front` | — |
| `audit-subscriber` | `fabric`, `obs` | — |
| `microscope` | `fabric` | — |
| `netvis` | `fabric` | — |
| `consistency-aggregator` | `fabric` | — |
| `crypto-posture` | `fabric` | — |
| `fabric-crawler` | `fabric` | — |
| `fabric-health` | `fabric` | — |
| `goat-topology` | `fabric` | — |
| `flashlight` | `fabric` | — |
| `grant-keyd` | `fabric`, `fed` | — |
| `herd` | `fabric` | — |
| `herd-connector` | `fabric` | — |
| `mesh-health` | `fabric` | — |
| `node-net-health` | `fabric` | — |
| `ntp-health-pub` | `fabric` | — |
| `kratos-selfservice-ui` | `front` | — |
| `panoscope` | `fabric` | — |
| `presence-health` | `fabric` | — |
| `stethoscope` | `fabric` | — |
| `time-health` | `fabric` | — |
| `peer-health` | `fabric` | — |
| `e2e-canary` | `supply` | — |
| `goat-get` | `front`, `supply` | — |
| `goat-docs` | `front` | — |
| `isitup` | `obs` | — |
| `goat-logship` | `obs` | — |
| `surface-visit` | `front`, `obs` | — |
| `node-exporter` | `obs` | — |
| `relay-health` | `edge` | — |
| `relay-health-cloud` | `edge` | — |
| `oauth2-proxy-surface-upstream-mtls` | `front` | TM-front-1 |
| `dataflows` | `fabric` | — |
| `gym` | `front` | — |
| `minio-console` | `obs` | — |
| `goat-map` | `fabric` | — |
| `goat-relay` | `edge` | — |
| `crutch-tier` | `edge`, `front` | — |
| `goat-processors-runner` | `fabric`, `supply` | — |
| `goat-xf-pipe-zenoh` | `fabric`, `supply` | — |
| `goat-feeds` | `fabric`, `supply` | — |
| `goatrope` | `fabric`, `supply` | — |
| `scapegoat` | `fabric`, `supply` | — |
| `first-bite` | `fabric`, `supply` | — |
| `billie-platform` | `fabric`, `supply` | — |
| `billie-kid-weather-station-bite` | `fabric`, `supply` | — |
| `vendor-bridge-picogrid-ecn` | `fed`, `supply` | — |
| `compliance-proxy` | `front` | — |

### Hops

| Hop group | Sections | Threats |
|---|---|---|
| Browser to the front door | `front` | — |
| Front door to web services, sidecars and second-layer proxies | `front` | — |
| Sign-in sidecars and other callers to the sign-in issuer | `front` | — |
| Sign-in services to each other and to their admin ports | `front` | — |
| Every service to the database; replication | `state` | — |
| Mesh control | `mesh` | — |
| Peers to the relays | `edge`, `mesh` | — |
| Programs to the data router; router to router; partner to edge router | `fabric`, `fed` | — |
| The router's management interface | `fabric` | — |
| Application services to each other | `front`, `fabric` | — |
| Services to object storage | `obs` | — |
| SPIRE agent to server | `fabric` | — |
| Monitoring inside the goatnet | `obs` | — |
| Monitoring to outside paging, mail and log services | `obs` | — |
| Boundary host to its receiver and to the data router | `fed` | — |
