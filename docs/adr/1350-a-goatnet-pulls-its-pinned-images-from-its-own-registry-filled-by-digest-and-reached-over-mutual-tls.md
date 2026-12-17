# ADR 1350 — A goatnet pulls its pinned images from its own registry, filled by digest and reached over mutual TLS

| Field | Value |
|---|---|
| Status | Proposed — built in part, off by default: the registry role `goat-registry` and the host trust in `docker-engine` (build step 2), and the pin rewrite for every image in the pin table (step 3). Not built: role-default image pins, dropping the outside-registry login, the registry image in the pin table, and the fill (steps 3 to 5). Design: [`goat-image-registry.md`](../design/goat-image-registry.md) |
| Date | 2026-12-16 |
| Repo scope | goat core (goatbuilder, the pin renderer, the site-cache host roles, the `docker-engine` role) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1277](1277-one-signed-site-bundle-is-the-cold-start-artifact.md) decision 6 (the bundle fills the site cache) · [ADR 0703](0703-pinned-digests-and-pin-regression-ci.md) (pinned digests) · [ADR 0407](0407-internal-x509-ca-for-service-tls.md) (internal X.509 CA) · [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md) (provenance for goatcore's own images; proposed, its check before use not built) · [`pluggable-dependencies.md`](../design/pluggable-dependencies.md) row 13 (goatlite's `image_registry`) |

## TL;DR (for a layperson)

Every machine in a goatnet runs software delivered as container images. Today
each machine downloads those images from public registries on the internet,
and to download goat's private images it keeps a long-lived password on disk.
This record decides that each goatnet keeps its own copy of exactly the images
it has pinned, in a registry on the machine that already holds its other
caches. Machines download only from there, and prove who they are with a
certificate from the goatnet's own authority instead of a password. A goatnet
with no internet fills the registry from the site bundle it already
receives.

## Context

Images are pinned by digest (ADR 0703), so what a host runs is fixed by the
pin, not by the registry it is pulled from. Where the bytes come from is still
an exposure: each pull depends on an outside registry being reachable, and a
private image needs a read credential stored on every host that pulls it.

The tree has three partial answers. A goatlite can already point its goat
images at a registry the team holds (`lite.image_registry`,
`ops/recipes/local-registry/`). The site-cache host runs a pull-through cache,
but the container runtime uses it for Docker Hub only. A per-site registry
kept in sync from the cloud on a timer is written and switched off; ADR 1277
did not choose it, because it adds a second site-local image source and a
second timer. ADR 1277 decision 6 says the site bundle fills the site cache.

A probe on Docker 29.1.3 with the containerd image store found that a mirror
for `ghcr.io` declared in `hosts.toml` is not used, so the runtime cannot be
pointed at a mirror for goat's images without changing the image references.

## Decision

1. **One registry per site, on the site-cache host.** It holds exactly the
   images the goatnet's pin table names, goat's and third-party, by digest. It
   is a plain registry, not a pull-through cache: it serves only what was put
   in it, and can be filled from a bundle.
2. **goatbuilder fills it by digest, at a pin change, before the deploy that
   uses the pin.** From upstream on a connected goatnet; from the site bundle's
   image layout on a goatnet with no route out. A copy that changes a digest is
   refused. The fill copies each image's signature and attestations with it.
   There is no timer. Digests no pin names are removed after the next fill,
   except the previous pin set and every image a host's newest rollback-ledger
   row names as its `prior_ref`, so a rollback can always reach its image.
   Offline, signatures and attestations come from the same bundle. For each
   image goatcore builds, `goatbuilder bundle`, on the connected machine that
   builds the bundle, writes the image's signed provenance and SBOM
   attestations (the Sigstore bundles goatbuilder fetches online, ADR 1318)
   into the bundle. The bundle's `manifest.json` lists each one by its image
   digest; the manifest is an index, not a trust root, and nothing is trusted
   because it lists it (ADR 1279 decision 2). The fill stores them in the
   registry as referrers of that digest, so that ADR 1318's check, once built,
   verifies them there with no network, as it would online: signature, signer
   identity and the transparency-log proof inside each Sigstore bundle. A
   goatcore image whose attestations are missing from the bundle is refused
   at the fill. Upstream images, which ADR 1318 leaves out, are checked by digest, offline as online.
   The registry's own image is a pin in the pin table like any other, so
   `goatbuilder bundle` carries it in the site bundle. On a goatnet with no
   route out, the fill loads it by digest from the bundle's image layout into
   the site-cache host's Docker before it starts the registry; the registry
   never serves its own image.
3. **Hosts reach it through rewritten pins.** A goatnet-level `image_registry`
   setting rewrites every pin to the registry, keeping its name and digest, as
   goatlite's setting does. Unset, the render is unchanged.
4. **Reads need a client certificate.** The read listener requires mutual TLS
   from the goatnet's internal CA (ADR 0407): each host holds its own client
   certificate under `/etc/docker/certs.d/<registry>/`, and the CA that
   verifies the server is installed beside it. No anonymous reads, no
   `insecure-registries` entry, no token server.
5. **Reads and writes are separate listeners on one store.** The read listener
   is read-only. The write listener takes the fill's credential and listens on
   loopback only; goatbuilder reaches it over the run's existing SSH
   connection. No consumer host holds a write credential.
6. **The upstream credential stays with the fill.** The fill reads upstream
   with a short-lived read token goatbuilder mints for the run, never a
   long-lived one. When `image_registry` is set, consumer hosts hold no login
   for an outside registry.
7. **Integrity does not move.** The pin's digest decides what runs; the
   registry only serves bytes. ADR 1318 proposes a provenance check before
   use, not built; it covers only an image whose pin names an
   `image_workflow` in a repository whose image workflows attest. When it is
   built it applies unchanged to an image pulled from the registry.

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| A pull-through cache for every upstream | The runtime uses a mirror for Docker Hub only (probed); a pull-through cache cannot be filled from a bundle, and it serves whatever is asked for rather than the pinned set |
| The switched-off per-site registry with a cloud sync timer | Not chosen in ADR 1277: a second image source and a second timer. It stays in the tree, switched off |
| Anonymous reads on the site network | Any process that reaches the network can enumerate and pull every image; a client certificate names the host and can be withheld |
| Short-lived read tokens from a token service | Needs a token service on every site and works offline only while it runs; mutual TLS uses the CA the goatnet already has |
| Leave hosts pulling from upstream | Every pull stays tied to the internet and every host keeps a stored read credential |

## Consequences

**Positive.** A goatnet with no route out deploys and rolls back from its own
registry. Consumer hosts hold no registry password. The set of images a site
can pull is the set its pins name.

**Negative.** The site-cache host becomes a dependency of every pull of a new
image (a host that already holds an image by digest does not pull it). Every
host needs a client certificate, issued and renewed with the internal CA's
existing tooling. The registry's storage grows with two pin sets.

## Assessor view (SCA-R)

Supports configuration management and least functionality (CM-2, CM-7):
hosts can pull only pinned images, from one place. Supports identification
and authentication of devices (IA-3) through per-host certificates from the
goatnet's CA, and removes a stored shared credential from every host (IA-5).
Supports supply-chain controls (SR-3, SR-4) by keeping digest pins, and the
attestations ADR 1318's check will read, unchanged across the copy. Residual
risk: compromise of the site-cache host lets an attacker deny pulls, not substitute content, because
pins are by digest.

## Trigger conditions for revisit

- The container runtime uses a per-registry mirror for `ghcr.io` and other
  registries: the pin rewrite may then be replaced by mirror configuration.
- A goatnet needs more than one site-cache host per site.
- The internal CA moves to online issuance: certificate lifetimes may then be
  shortened.
