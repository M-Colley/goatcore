# Internal TLS CA — design

> **Anchor:** [ADR 0407 — Internal X.509 CA for service TLS](../adr/0407-internal-x509-ca-for-service-tls.md).
> Implementation tracker: `../project/implementation-plan.md` Block 22J.
> Trust root: the offline CA key of ADR 0406, an ECDSA P-256 key (`ops/enrollment/ca/age_ca.go`).
> First consumer: Block 22 wg-cp0 silent control plane at vega.

This doc concretizes the X.509 issuance machinery and the
operator workflow for getting a TLS cert onto a service host.
ADR 0407 is the *why*; this is the *how*.

## 1. Trust hierarchy at a glance

```
Offline-CA ECDSA P-256 root  (age-encrypted file in dev mode; YubiKey-PIV per [ADR 0406])
  │
  ├──► CBOR-bundle signing  (offline-enrollment.md)        — existing
  │
  └──► X.509 leaf certificates  (this doc)                 — new under ADR 0407
        ├── leaf: node-A mgmt-API     CN=mgmt.vega.netbird.legacy.example
        ├── leaf: node-B mgmt-API     CN=mgmt.vega.netbird.legacy.example (same SAN set, different key)
        ├── leaf: node-A signal       CN=signal.vega.netbird.legacy.example
        └── leaf: ...future per-service certs as services land...
```

Single tier — root signs leaves directly. No intermediate. ADR
0407 §"Decision" + §"Trigger conditions for revisit" cover the
when-to-add-an-intermediate pivot.

## 2. Key + cert encoding

| Artifact | Algorithm | Encoding | Format |
|---|---|---|---|
| Root private key | ECDSA P-256 | PKCS8 inside age-encrypted file (dev) or YubiKey-PIV slot 9c (prod future) | unchanged from ADR 0406 |
| Root public key | ECDSA P-256 | PEM SubjectPublicKeyInfo | available today via `Signer.PublicKey()` |
| Root self-signed cert | ECDSA P-256, signed with ECDSA SHA-256 | X.509 v3, PEM | **new — this doc** |
| Leaf private key | ECDSA P-256 (x509ca default; Ed25519 when the caller asks for `LeafKeyEd25519`) | PKCS8 PEM | new — generated per cert |
| Leaf cert | the leaf key's algorithm, signed with ECDSA SHA-256 | X.509 v3, PEM, signed by root | new |
| Trust anchor for distribution | DER-encoded root cert | binary | embedded in CBOR bundle as `tls_trust_anchor` |

The root cert is technically self-signed (root is its own issuer)
but we generate it once at CA-init time and ship it forever. Root
cert validity: 10 years. Re-issued only if the root key rotates.

## 3. Cert template (every leaf cert)

```
Version:               3
Serial Number:         random 128-bit (RFC 5280)
Issuer:                O=goat, OU=offline-ca, CN=goat Root CA
Subject:               O=goat, OU=<site_id>, CN=<service-fqdn>
Validity:              now → now+1 year
Subject Alt Names:     <FQDN>, <wg-cp0 internal IP>, 127.0.0.1, <mesh-IP if known>, <VIP if applicable>
Public Key:            ECDSA P-256 (leaf; cert-sign -key-type auto picks it for serverAuth, Ed25519 for other EKUs)
Signature Algorithm:   ECDSA with SHA-256 (the P-256 root signs this)
Key Usage:             digitalSignature, keyEncipherment
Extended Key Usage:    serverAuth (also clientAuth if mTLS planned)
Basic Constraints:     CA:FALSE
SubjectKeyID:          leftmost 160 bits of SHA-256 of the leaf's subjectPublicKey (RFC 7093 §2 method 1)
AuthorityKeyID:        the issuer's SubjectKeyID, as stored in its certificate
```

Notes:

- **SAN list is exhaustive** — every address a peer might use to
  reach this service. WireGuard tunnels and keepalived VIPs both
  count. Operator runs `cert-sign` with explicit SAN list; no
  guessing.
- **CN matches the canonical FQDN** even when peers reach by IP.
  TLS clients verify SAN; CN is for human inspection. Don't
  duplicate FQDN as both CN and SAN; just use SAN.
- **No `serverAuth`-only restriction** when a service needs mTLS —
  add `clientAuth` and re-run cert-sign for the same service.

## 4. Issuance interface

### 4.1 Go package — `ops/enrollment/x509/`

```go
package x509ca

// IssueCert produces a leaf X.509 certificate signed by the offline CA root.
//
// Inputs:
//   leaf:    template carrying SANs, CN, validity period
//   signer:  ca.Signer (existing — age-file in dev mode, YubiKey-PIV per ADR 0406)
//   rootCert: the root self-signed cert (loaded from ca-init output)
//
// Output:
//   pem-encoded leaf cert + leaf private key + leaf SPKI hash
//
// Audit:
//   each call writes a JSON line to the operator-laptop's audit log
//   (path: ~/.goat/ca-audit.jsonl). Bundled into the next
//   online sync per ADR 0406 audit trail.
func IssueCert(leaf *LeafTemplate, signer ca.Signer, rootCert *x509.Certificate) (*Issued, error)

type LeafTemplate struct {
    CommonName    string
    Organization  string   // default: "goat"
    OrgUnit       string   // site_id or service-class
    SANs          []string // hostnames + IPs (mixed types resolved internally)
    Validity      time.Duration
    EKU           []x509.ExtKeyUsage
}

type Issued struct {
    CertPEM  []byte
    KeyPEM   []byte
    SPKI     []byte // for AuthorityKeyID linkage
    Serial   *big.Int
    NotAfter time.Time
}
```

Implementation notes:

- The leaf keypair (ECDSA P-256 by default, Ed25519 for `LeafKeyEd25519`) is generated **inside `IssueCert`** so
  the leaf private key never crosses a process boundary. Caller
  receives PEM bytes and writes them under their own custody.
- SAN parsing: `net.ParseIP()` first → if nil, treat as DNS name.
- Serial: `crypto/rand` → 128-bit big.Int.
- Signature: `signer.Sign(tbsCertificateBytes)` — uses existing
  ca.Signer interface unchanged. The TBS bytes are produced via
  `x509.CreateCertificate` with a custom signer adapter.

### 4.2 Operator CLI — `ops/enrollment/cmd/cert-sign/`

```
cert-sign \
  --root-cert ops/enrollment/ca/dev/root-cert.pem \
  --root-key ops/enrollment/ca/dev/ca.key.age \
  --age-identity ~/.config/age/keys.txt \
  --site-id vega \
  --cn mgmt.vega.netbird.legacy.example \
  --san 198.18.0.1 \
  --san 127.0.0.1 \
  --san mgmt.vega.netbird.legacy.example \
  --validity 8760h \
  --eku serverAuth \
  --out-cert ./out/mgmt-vega-a-cert.pem \
  --out-key  ./out/mgmt-vega-a-key.pem
```

Flags follow the established pattern of `ca-init` (which already
takes `--mode dev|prod`, `--out`, etc.). The `--root-key` +
`--age-identity` pair drives the dev-mode signer. Production-mode
signing, which reads `--yubikey-slot 9c` against ADR 0406's YubiKey
backend, is designed, not built: `cert-sign` signs only with a key
in an age file today, so on a production goatnet it refuses
(section 4.4).

Output written to two files; mode `0400 root:root` enforced by the
CLI before exit. Audit-log line written before exit.

### 4.3 First-run — root cert generation

```
ca-init --mode dev --out ops/enrollment/ca/dev/ca.key.age ...
```

today produces an age-encrypted ECDSA P-256 *key* but no X.509 cert.
We extend `ca-init` with a `--gen-root-cert <path>` flag that
generates a self-signed X.509 v3 root cert from the just-created
key, validity 10 years, written to the given path. Existing
ca-init invocations without the flag continue to work.

### 4.4 A production goatnet refuses a development CA

A goatnet whose site declares `goatnet_rung: prod` in
`ops/ansible/group_vars/<site>_hosts/vars.yml` (ADR 1282) signs
nothing with a development CA, and fails with GB-696. A CA is a
development CA when its id starts with `dev-`, as every CA
`ca-init --mode dev` makes, or when its private key is an
age-encrypted file. A goatnet that declares no `goatnet_rung` is
not checked; a value other than `dev`, `preprod`, `prod` or `lab` is
refused, so a misspelled `prod` does not turn the check off. The
refusal takes effect on a goatnet when its site declares the line.
A joining site that declares none takes its founder's.

| Where | What refuses | Status |
|---|---|---|
| `cert-sign`, `bundle-create`, `intent-sign`, `name-snapshot-sign` | refuse to sign with a development CA when given `--goatnet-rung prod` or `GOATNET_RUNG=prod` (`ops/enrollment/ca/rung.go`) | built |
| `ca-init` | refuses `--mode dev` on prod | built |
| `ops/scripts/mint-site-certs.sh` | reads the rung from group_vars, refuses on prod before any tool runs (it signs only with an age-file key), hands the rung to `cert-sign` | built |
| goat-zenoh-portal role | refuses to deploy a portal that would sign with a development CA on prod; puts `GOATNET_RUNG` in the portal's env file, which its `cert-sign` inherits | built |
| `operator-onboard.yml`, `operator-tier-onboard.yml`, `wg-cp0-rotate-bundles.yml` | `ops/ansible/tasks/assert-production-ca.yml` before they sign (a site without a rung takes its founder's if it joins one, else the goatnet's); the rung handed to the tool | built |
| goatbuilder intent signing (`release`, `fastlane`) | hands `intent-sign` the rung of the goatnet's member groups, each member's own or else `group_vars/all.yml`'s; prod when any member's is prod; refuses a value outside the four on any member | built |
| `goatbuilder standup` | stops at its certificate phase, where `mint-site-certs.sh` refuses | built |
| `goatbuilder pins --check`, a standup check before the first phase | refuse a committed intent signed by a development CA on prod, and a founder's `dev-` CA before anything is changed | designed, not built |
| production signing with a YubiKey in `cert-sign`, `intent-sign` and `name-snapshot-sign` | the signer a production goatnet uses | designed, not built |

`goatnet_rung` is read from the site's group_vars. A site that
declares it only in its inventory `.ini`, as
`ops/bootstrap/examples/zagros-host-site.ini` does, is checked by a
play on its hosts but not by `mint-site-certs.sh` or goatbuilder:
declare it in the group_vars.

## 5. Trust distribution

### 5.1 Bundle format extension

Existing CBOR bundle ([offline-enrollment.md](offline-enrollment.md) §3)
gains one field:

```cbor
tls_trust_anchor: bstr  ; DER-encoded root X.509 cert
```

Optional via `omitempty`. Bundles issued before this ADR don't
carry it; peer software treats absent → "no internal TLS CA in
trust set" (graceful for the legacy dev/test envs that don't
need internal TLS).

`ops/enrollment/bundle/bundle.go` adds the field with a unit test
asserting:
- DER round-trip (encode → decode → byte-equal)
- Bundle signature still valid after the field addition (CBOR
  canonical encoding stays stable)
- Bundle without the field still validates (back-compat)

### 5.2 Peer-side trust install

Peer software (snitch / netbird daemon / future agents) reads
`tls_trust_anchor` from its bundle on boot and adds it to the TLS
verification CA pool used for outbound HTTPS calls into the
mgmt-plane. Standard `crypto/tls.Config.RootCAs` pattern.

For node-A self-enrollment (no bundle round-trip per
wg-cp0-prod.md §"Day-1 simplification"),
Ansible drops the same root cert PEM into
`/etc/ssl/certs/goat-root.pem` and netbird daemon points
at it via `--root-ca` (or equivalent flag).

## 6. Service-host integration — Traefik

### 6.1 Compose service definition

Added to [`ops/compose/mgmt-host/docker-compose.yml`](../../ops/compose/mgmt-host/docker-compose.yml)
as a new top-level service:

```yaml
traefik:
  image: traefik:v3.2.3@sha256:<pin>
  container_name: traefik
  restart: unless-stopped
  command:
    - --providers.file.directory=/etc/traefik/dynamic
    - --providers.file.watch=true
    - --providers.docker=true
    - --providers.docker.exposedbydefault=false
    - --entrypoints.websecure.address=:443
    - --entrypoints.metrics.address=:8082
    - --metrics.prometheus=true
    - --log.level=INFO
    - --accesslog=true
  ports:
    - "443:443"
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock:ro
    - /etc/goat/tls/:/etc/goat/tls/:ro
    - /etc/traefik/dynamic/:/etc/traefik/dynamic/:ro
  networks:
    - mgmt
  deploy:
    resources:
      limits:  { cpus: "0.5", memory: 256M }
      reservations: { memory: 64M }
```

Cert and key live on the host filesystem (mounted read-only into
Traefik) so the cert-rotation operator step is "Ansible push +
docker compose restart traefik" rather than "rebuild image."

### 6.2 Dynamic config (Ansible-rendered)

`ops/ansible/templates/traefik-mgmt-host-dynamic.yml.j2`:

```yaml
tls:
  options:
    default:
      minVersion: VersionTLS13
      cipherSuites:
        # AES-GCM only: ADR 1302 decision 1 removes ChaCha20-Poly1305
        - TLS_AES_256_GCM_SHA384
  certificates:
    - certFile: /etc/goat/tls/mgmt-a/cert.pem
      keyFile: /etc/goat/tls/mgmt-a/key.pem

http:
  routers:
    mgmt-api:
      rule: "Host(`mgmt.{{ site_id }}.netbird.legacy.example`) || Host(`{{ wg_cp0_internal_ip }}`)"
      entryPoints: [websecure]
      service: management-a
      tls: {}
  services:
    management-a:
      loadBalancer:
        servers:
          - url: "http://management-a:33073"
```

Future routers (dashboard, Ory, etc.) drop in as additional
entries under `http.routers` without touching this design.

### 6.3 Cert delivery — Ansible role `traefik`

```
ops/ansible/roles/traefik/
├── defaults/main.yml      # var defaults: traefik_image_pin, mount paths
├── tasks/main.yml         # render dynamic config, push cert+key, ensure compose up
├── templates/
│   └── traefik-dynamic.yml.j2
└── handlers/main.yml      # restart traefik on cert/config change
```

Tasks order:
1. Ensure `/etc/goat/tls/<service>/` dir exists, mode 0700 root
2. Push `cert.pem` (mode 0644 root:root) — sourced from operator
   laptop var `traefik_cert_files[<service>]`
3. Push `key.pem` (mode 0400 root:root) — same source pattern
4. Render dynamic config, mode 0644
5. Ensure traefik service is up via compose (notifies handler if
   any of the above changed)

Cert files come **from the operator laptop**, not generated on
the target host. Each `cert-sign` ceremony produces files the
operator commits to a local-only path under their `~/.goat/`
state dir; Ansible reads them via `lookup('file', ...)`.

### 6.4 management-a's trust on a LAN site

Status: built.

The management server validates dashboard tokens against the issuer's
JWKS, which it fetches from the public issuer URL through Traefik. On a
LAN site Traefik serves the internal-CA certificate, so management-a needs
the root in its trust store. `lan-traefik-routes.yml` builds
`<tls_root>/lan-trust-bundle.pem` (the system CAs plus the delivered
mgmt-identity chain, which ends in the root) and renders
`/opt/mgmt-host/docker-compose.lan-tls.yml`, which mounts the bundle into
management-a and sets `SSL_CERT_FILE` to it.

Traefik depends on management-a in `ops/compose/mgmt-host/docker-compose.yml`,
so any `docker compose up` of traefik also recreates management-a from the
files that call names. Without the overlay, management-a comes back with no
`SSL_CERT_FILE`, the JWKS fetch fails with `x509: certificate signed by
unknown authority`, and every dashboard call answers 401. So:

| Where | What keeps the overlay |
|---|---|
| a bare `docker compose` in `/opt/mgmt-host` | `.env` `COMPOSE_FILE` names it; `lan-traefik-routes.yml` pins it and `mgmt-host.yml` renders the same value |
| a call with an explicit `-f` set (`mgmt-host.yml`, the `traefik` role) | names `docker-compose.lan-tls.yml` when it exists |
| a management-a recreated without it anyway | `lan-traefik-routes.yml` reads the running container and re-ups it when `SSL_CERT_FILE` is absent, not only when the files changed |
| a new call | `ops/ci/check-compose-overlay-safety.sh` refuses an explicit `-f` set that can recreate traefik or management-a without the ACME and lan-tls overlays |

### 6.5 oauth2-proxy sidecars' trust on a LAN site

Status: built.

Each oauth2-proxy sidecar runs OIDC discovery against the site Hydra at
`https://oauth2.<site>.<zone>/`. On a LAN site Traefik serves that name with
an internal-CA certificate, which the oauth2-proxy image does not trust. The
`oauth2-proxy-provider-ca` role takes the goatnet's root by the rule the
onboard runner uses (`ops/enrollment/ca/<join_founder_site or site_id>/root-cert.pem`
when `dashboard_cert_delivery_mode` is `file` and `netbird_api_ca` is not
`public`) and places it at `/opt/mgmt-host/oauth2-proxy-provider-ca.pem`. The
sidecar mounts it read-only at `/etc/oauth2-proxy/provider-ca.pem` and its env
file sets `OAUTH2_PROXY_PROVIDER_CA_FILES` to it, with
`OAUTH2_PROXY_USE_SYSTEM_TRUST_STORE=true` so the public roots stay trusted
alongside it. Where no CA is declared the sidecar gets neither.

| Role | How the mount is rendered |
|---|---|
| `oauth2-proxy-dashboard` (and its admin instance), `oauth2-proxy-id-console` | an overlay `/opt/mgmt-host/docker-compose.<service>.provider-ca.yml` from the shared role, named in the role's `docker compose` calls and in `mgmt-host-compose-watch`'s file list; removed where no CA is declared |
| `oauth2-proxy-surface` | its own compose template |

## 7. Operator workflow

### 7.1 First-time CA setup (one-time per environment)

```
# 1. Generate the ECDSA P-256 root key (dev mode)
ca-init --mode dev \
  --out ops/enrollment/ca/dev/ca.key.age \
  --recipients "$AGE_PUB,$AGE_BREAK_GLASS_PUB" \
  --gen-root-cert ops/enrollment/ca/dev/root-cert.pem
```

The recipients are age public keys, all classic X25519 (`age1...`) or all
post-quantum hybrid ML-KEM-768 + X25519 (`age1pq1...`, what `age-keygen` 1.4
makes by default). age refuses to encrypt to a mix, and so does `ca-init`
(`parseRecipients`, `ops/enrollment/cmd/ca-init/main.go`). This is built:
`ca-init` and `cert-sign` read either kind of key with `filippo.io/age` v1.3.1.

`--gen-root-cert` is the new flag (§4.3). The root cert PEM goes
into the bundle generator's input set so future bundles carry
the trust anchor.

### 7.2 Issue a leaf cert

```
cert-sign \
  --site-id vega \
  --cn mgmt.vega.netbird.legacy.example \
  --san 198.18.0.1 --san 127.0.0.1 --san mgmt.vega.netbird.legacy.example \
  --validity 8760h \
  --out-cert ~/.goat/state/vega/mgmt-a-cert.pem \
  --out-key  ~/.goat/state/vega/mgmt-a-key.pem
```

Audit line written. Operator verifies cert is correct:

```
openssl x509 -in ~/.goat/state/vega/mgmt-a-cert.pem \
  -noout -text | grep -E "Subject:|DNS:|IP:|Not After"
```

### 7.3 Push to host via Ansible

Use the dedicated `traefik-refresh.yml` helper (lands 2026-05-08) — re-renders dynamic config + re-pushes certs without re-running the rest of `site-bootstrap.yml`. Same shape as a `kratos-refresh` or `signal-refresh` would have if needed:

```
cd ops/ansible
OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ansible-playbook \
  -i inventory/hosts.ini -i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini \
  traefik-refresh.yml -e site_id=vega -l mgmt-vega-01
```

Useful for: cert rotation pushes, Traefik dynamic-config edits (added router, new TLS option, attached middleware), per-service cert-key swaps. Traefik's `--providers.file.watch=true` picks up the rendered dynamic.yml without a container restart, so this is safe to run under traffic.

Idempotent — Ansible only marks tasks `changed` if the underlying content changed; the file-watcher only reloads if `dynamic.yml` actually changed.

### 7.4 Rotation (annual)

Same as 7.2 + 7.3. Old cert files overwritten on the host;
Traefik picks up the new files (file-watch enabled).

### 7.5 Compromise response (ad-hoc)

1. Re-issue every cert under the current root (loop §7.2 over the
   cert manifest tracked in `~/.goat/state/<site>/manifest.yaml`).
2. Push all new certs via Ansible (`-t traefik` across the whole
   inventory).
3. Note: this does **not** revoke the compromised cert at peers
   that have it cached. CRL/OCSP day-1-out-of-scope per ADR 0407
   §"Decision."
4. If root-key compromise: full re-issue including the bundle CRL
   field flipping every issued bundle. Larger ceremony per ADR
   0406.

### 7.6 The ceremony as one script, run by CI

Sections 7.1 and 7.2 are one script, `ops/ceremonies/ca-cert-signing.sh`,
for the example goatnet zagros with synthetic keys
([ADR 1320](../adr/1320-the-documented-ceremonies-are-scripts-ci-runs-against-software-tokens.md)).
It creates the CA key and root certificate, checks them with
`ca-init --verify`, issues one leaf with `cert-sign`, checks the leaf with
`openssl`, and checks that a second `ca-init` over the same key is refused
(threat TM-ca-4 in [the threat model](../security/threat-model.md)). Built:
`.github/workflows/ceremonies.yml` runs it every night and on every pull
request that changes `ops/enrollment/` or the script, in the image built from
`ops/ceremonies/image/Dockerfile`, so a pull request that renames or removes
a flag the ceremony uses fails there. The check is not required.

The block below is the script, byte for byte.
`ops/ci/check-ceremony-runbooks.py` refuses a difference, and
`python3 ops/ci/check-ceremony-runbooks.py --write` copies the script in.

To run it: `GOFIPS140=v1.0.0-c2097c7c go build -o <bin> ./cmd/ca-init ./cmd/cert-sign filippo.io/age/cmd/age-keygen`
in `ops/enrollment`, put `<bin>` on `PATH`, and run
`bash ops/ceremonies/ca-cert-signing.sh <empty directory>`.

<!-- ceremony: ops/ceremonies/ca-cert-signing.sh -->
```bash
#!/usr/bin/env bash
# The certificate-signing ceremony of docs/design/internal-tls-ca.md section 7:
# create the CA key and its root certificate, check them, issue one leaf
# certificate, and check the leaf. The runbook shows this file verbatim
# (ops/ci/check-ceremony-runbooks.py refuses a difference), and CI runs it
# every night and on every change to the commands it calls (ADR 1320).
#
# Usage: bash ops/ceremonies/ca-cert-signing.sh <empty-directory>
# Needs on PATH: ca-init, cert-sign, age-keygen, openssl.
# Every key it makes is synthetic, for the example goatnet zagros.
set -euo pipefail

work="${1:?usage: ca-cert-signing.sh <empty-directory>}"
if [ ! -d "$work" ] || [ -n "$(ls -A "$work")" ]; then
  echo "ca-cert-signing: $work must be an existing empty directory" >&2
  exit 2
fi
cd "$work"
mkdir -p ca public-keys state

echo "step 1: two age identities, the operator's and the break-glass holder's"
age-keygen -o operator.key 2>/dev/null
age-keygen -o break-glass.key 2>/dev/null
operator_pub="$(age-keygen -y operator.key)"
break_glass_pub="$(age-keygen -y break-glass.key)"

echo "step 2: the CA key, encrypted to both identities, and its root certificate"
ca-init --mode dev \
  --id zagros-ca \
  --out ca/ca.key.age \
  --recipients "$operator_pub,$break_glass_pub" \
  --age-identity operator.key \
  --gen-root-cert ca/root-cert.pem \
  --root-cn "zagros Root CA" \
  --public-key-dir public-keys

echo "step 3: check the CA: recipients, root subject, public key"
ca-init --verify \
  --out ca/ca.key.age \
  --root-cert ca/root-cert.pem \
  --public-key public-keys/dev-zagros-ca.pem

echo "step 4: issue a leaf certificate for the management host of site-a"
cert-sign \
  --root-cert ca/root-cert.pem \
  --root-key ca/ca.key.age \
  --age-identity operator.key \
  --ca-id dev-zagros-ca \
  --site-id site-a \
  --cn mgmt.site-a.zagros.example.org \
  --san 192.0.2.10 \
  --san 127.0.0.1 \
  --san mgmt.site-a.zagros.example.org \
  --validity 8760h \
  --eku serverAuth \
  --out-cert state/mgmt-a-cert.pem \
  --out-key state/mgmt-a-key.pem \
  --audit-log state/ca-audit.jsonl

echo "step 5: check the leaf: it chains to the root and carries its names"
openssl verify -CAfile ca/root-cert.pem state/mgmt-a-cert.pem
openssl x509 -in state/mgmt-a-cert.pem -noout -text \
  | grep -E "Subject:|DNS:|IP Address:|Not After|TLS Web Server Authentication"
openssl x509 -in state/mgmt-a-cert.pem -noout -ext subjectAltName \
  | grep -q "DNS:mgmt.site-a.zagros.example.org"
openssl x509 -in state/mgmt-a-cert.pem -noout -ext subjectAltName \
  | grep -q "IP Address:192.0.2.10"
test "$(stat -c %a state/mgmt-a-key.pem)" = 400
test "$(wc -l < state/ca-audit.jsonl)" -eq 1

echo "step 6: a second run over the same CA key is refused and changes nothing"
before="$(openssl dgst -sha256 ca/ca.key.age)"
if ca-init --mode dev \
  --id zagros-ca \
  --out ca/ca.key.age \
  --recipients "$operator_pub,$break_glass_pub" 2>/dev/null; then
  echo "ca-cert-signing: ca-init overwrote an existing CA key" >&2
  exit 1
fi
test "$before" = "$(openssl dgst -sha256 ca/ca.key.age)"

echo "ceremony complete: root ca/root-cert.pem, leaf state/mgmt-a-cert.pem"
```

## 8. Monitoring

- Prometheus blackbox_exporter probe to `https://198.18.0.1:443/`
  reports `probe_ssl_earliest_cert_expiry`. Alert at 30 days from
  expiry (`certmanager` Grafana dashboard already has the panel
  shape from NETHOST; reuse.)
- Audit-log probe verifies one entry exists per `cert-sign`
  invocation; alert if Ansible deploys a cert without a matching
  audit-log entry within 24 hours.

## 9. What this doc is not

- **Not workload identity.** SPIFFE/SPIRE per
  ADR 0412 is a
  separate layer for short-lived workload SVIDs. ADR 1302 decision 4 makes it
  a required service on every site that carries that decision's line, deployed
  by the site playbooks. That is designed, not built (row 6 of
  [`validated-encryption-every-hop.md`](validated-encryption-every-hop.md)): no
  site playbook deploys SPIRE yet, and where a goatnet runs it today
  `ops/ansible/spire-deploy.yml` and
  `ops/ansible/spire-agent-deploy.yml` deploy it. Workload hops take
  SPIFFE certificates, and this CA issues a hop certificate only where SPIRE
  cannot run.
  This doc covers platform-service TLS (long-lived per-service
  certs).
- **Not threshold signing.** Block 43 FROST K-of-N over
  distributed YubiKey custodians lands later. The cert-sign CLI
  signs through the existing `ca.Signer` interface unchanged
  when threshold lands.
- **Not OCSP/CRL.** Out of scope for ADR 0407 day-1.
- **Not external CA federation.** If a partner's IdP needs to
  trust our internal CA, that's a per-partnership decision under
  [`mission-partner-sharing.md`](mission-partner-sharing.md);
  share the root cert PEM via the partnership artifact, not via
  this CA's automated channel.

## 10. Cross-references

- [ADR 0407](../adr/0407-internal-x509-ca-for-service-tls.md) — decision
- ADR 0406 — root custody
- [ADR 0314](../adr/0314-no-public-dns-for-control-plane.md) — why no LE
- [ADR 0313](../adr/0313-silent-control-plane-outer-wg-wrap.md) — wg-cp0
- `wg-cp0-prod.md` — first consumer (mgmt-API at 198.18.0.1:443)
- [`offline-enrollment.md`](offline-enrollment.md) — bundle format (gains `tls_trust_anchor`)
- [`../adr/INDEX.md`](../adr/INDEX.md) — full ADR series
- `../project/implementation-plan.md` Block 22J — implementation tracking
