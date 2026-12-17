# A goatnet's own image registry

**Status:** built in part, off by default: the registry role and the host trust (section 2 and section 5, build step 2). Designed, not built: the pin rewrite, the registry image in the pin table, and the fill (steps 3 to 5). Decision: [ADR 1350](../adr/1350-a-goatnet-pulls-its-pinned-images-from-its-own-registry-filled-by-digest-and-reached-over-mutual-tls.md).

Each site of a goatnet runs one registry on its site-cache host. It holds
exactly the images the goatnet's pin table names, by digest. goatbuilder fills
it before a deploy; hosts pull from it with a client certificate from the
goatnet's internal CA. This page says what each part is, what it reuses, and
how it is built.

## 1. What already exists

| Part | Where | Used here for |
|---|---|---|
| goatlite's `lite.image_registry`: the renderer rewrites goat's pins to a registry, same name and digest | `ops/scripts/goatlite-render.py`, `ops/goatbuilder/schema/goatbuilder-v1.schema.json` | the rewrite, extended to every goatnet and every pinned image |
| `ops/recipes/local-registry/`: `mirror` copies pinned images by digest and refuses a changed digest; `verify` re-checks | recipe and its CI job | the fill and verify logic goatbuilder calls |
| the site bundle: every pinned image by digest in one OCI image layout | `crates/goatbuilder/src/bundle.rs`, [`site-bundle.md`](site-bundle.md) | the offline fill source (ADR 1277 decision 6) |
| the site-cache host: package cache and a Docker Hub pull-through cache | `roles/apt-cacher-ng`, `roles/docker-registry-mirror`, `roles/site-cache-client` | where the registry runs |
| the internal X.509 CA and `cert-sign` (`serverAuth`, `clientAuth`) | [`internal-tls-ca.md`](internal-tls-ca.md), `ops/enrollment/cmd/cert-sign/` | the registry's server certificate and each host's client certificate |
| the per-host pull preflight | `ops/ansible/tasks/ghcr-pull-preflight.yml` | reads each pinned image from the registry before a deploy changes a host |

The per-site registry with a cloud sync timer (`ops/oci-substrate/`,
`roles/oci-substrate-*`) is switched off and is not used or changed here.

## 2. The registry

A new role, `goat-registry`, applied to the site-cache host, runs two
containers of Docker's `registry:3` image (pinned by digest) on one storage
directory:

| Listener | Binds to | TLS | Auth | Storage |
|---|---|---|---|---|
| read | the site-cache host's site address | server certificate from the internal CA; `http.tls.clientcas` is that CA | a client certificate the CA issued | read-only (`storage.maintenance.readonly`) |
| write | loopback | server certificate | the fill's password (htpasswd), held by goatbuilder for the run | read-write |

goatbuilder reaches the write listener through the run's SSH connection to the
site-cache host. The read listener mounts the storage directory read-only as
well. Garbage collection of blobs no manifest references is part of the fill
(step 5): it follows the fill's deletions, with the read listener left up.

Built: `ops/ansible/roles/goat-registry/`, applied by
`ops/ansible/goat-registry.yml`, off unless
`goat_registry_enabled` is true. It refuses to run without the site
address, the certificate files and the fill credential, and refuses a read
address of every interface.

Each container carries a service profile in the shape of the container
profile package (no capabilities, read-only root, no new privileges, pids
and memory limits).

## 3. The fill

At a pin change, before the deploy that uses it, goatbuilder:

1. lists every image the site's pins name (`standup-images.py --member <group>`);
2. for each digest the registry does not hold, copies it in by digest, from
   upstream (with a short-lived read token goatbuilder mints for the run) or,
   with `--bundle`, from the bundle's `images/` layout, and tags it
   by its pinned digest (not by the layout's own index);
3. for every image goatcore builds, whether or not step 2 copied it this
   time, stores any of its signed attestations (ADR 1318) the registry lacks
   as referrers of its digest (a copy by digest does not carry them);
4. refuses any copy whose digest differs, naming the image;
5. records the pin set it filled, and removes each digest named by none of:
   this set, the previous one, and the `prior_ref` of each host's newest
   rollback-ledger row (`/var/lib/goat/<component>/deploy-history.jsonl`, the
   image `ops/scripts/rollback.sh` goes back to). A deploy refused
   before its play writes a row leaves that row's `prior_ref` in force, so the
   fill keeps it until the host's deployment moves past it.

A fill of a registry that already holds every digest and every attestation
copies nothing. A fill is recorded only when every pinned digest and every
goatcore image's attestations are present, so an image copied by a fill that
then failed gets its attestations from the next one.

Offline, the signatures and attestations come from the bundle. A copy by
digest carries none. For each image goatcore builds, `goatbuilder bundle`, on
the connected machine that builds the bundle, writes the image's signed
provenance and SBOM attestations (the Sigstore bundles goatbuilder fetches
online, ADR 1318) into the bundle, listed by the image digest in
`manifest.json`. The manifest is an index, not a trust root (ADR 1279
decision 2): each attestation is trusted only through its own Sigstore
signature, checked against the digest the pin names. The fill stores them in
the registry as referrers of the image digest. ADR 1318's check (proposed, not
built) is to verify them from the registry as it would online: the
signature, the signer identity (the release workflow) and the transparency-log proof each Sigstore bundle carries,
so nothing is fetched. The fill refuses a goatcore image whose attestations are
missing from the bundle. Upstream images, outside ADR 1318, are checked by
digest, offline as online.

The registry's own image arrives the same way as every other pinned image.
It is a component of the pin table (`ops/pins/fleet-pins.yaml`, variable
`goat_registry_image`), carried by the site-cache host's group, so
`goatbuilder bundle` writes it into the site bundle. On a goatnet with no
route out, the fill's first act is to load that digest from the bundle's
`images/` layout into the site-cache host's own Docker, then start the
registry; the registry never serves its own image. On a connected goatnet
the host pulls it from upstream by digest, as for any pinned image.

## 4. The pins

A goatnet-level `image_registry` (`<host>[:<port>]/<namespace>`) in its
goatbuilder configuration rewrites every pinned image, goat's and
third-party, to the registry, keeping name and digest. The rewritten pins are
the goatnet's deviations in its pin table, signed as deviations are
([`environment-parity.md`](environment-parity.md) section 3). The renderer
refuses `image_registry` on a non-loopback address without the CA and client
certificate settings of section 5. Unset, the render is byte-identical.

## 5. Host trust

The `docker-engine` role, when `image_registry` is set, writes for the
registry's `host:port`:

| File in `/etc/docker/certs.d/<host:port>/` | Content | Mode |
|---|---|---|
| `ca.crt` | the internal CA certificate | 0644 |
| `client.cert` | this host's client certificate (`clientAuth`, CN the host's name) | 0644 |
| `client.key` | its key | 0600 root |

Certificates come from files on the controller, as other roles install
certificates (`<role>_tls_*_src`). `daemon.json` is not changed.

Built: `docker_engine_image_registry` (`<host>:<port>`) and
`docker_engine_image_registry_ca_src`, `_client_cert_src`, `_client_key_src`
in the `docker-engine` role (`tasks/image-registry-trust.yml`, tag
`image-registry-trust`); empty, nothing is written. Not built: leaving out the
host's login for the outside registry once its pins name the registry
(step 3).

## 6. Failure and rollback

| Case | What happens |
|---|---|
| Registry down | Hosts keep running; images already held by digest are not pulled. A deploy that needs a new image fails its preflight in seconds, naming the registry |
| Host without a valid client certificate | The pull is refused at the TLS handshake; the preflight names the certificate path |
| Fill copy changes a digest | The fill stops before any host changes, naming the image |
| Offline: a goatcore image's attestations are missing from the bundle | The fill refuses that image, naming it; the bundle is rebuilt on a connected machine |
| Roll back the registry | Unset `image_registry` and render: pins return to their upstream references. Connected, hosts pull them from upstream. Offline, upstream is unreachable: each affected host first loads the pinned images from the site bundle, which names each image by its pin so `docker load` registers it under the upstream reference (the load `standup --bundle` and `join-node --bundle` run before the pre-pull, [`site-bundle.md`](site-bundle.md)); then the deploy uses them without a pull |

## 7. Proof

| Probe | Result |
|---|---|
| An image filled from an OCI image layout keeps its multi-architecture index digest | kept |
| Pull by digest with only the CA in `certs.d`, no `insecure-registries`; refused without it | pulled; refused with `x509: certificate signed by unknown authority` |
| A copy by digest carries the cosign signature | it does not: the fill copies it |
| Read-only listener plus loopback write listener on one store | fill through the write listener; push to the read listener refused (405) |
| A `ghcr.io` mirror in `hosts.toml`, Docker 29.1.3, containerd image store | not used |
| Mutual TLS: `docker pull`, `docker compose pull`, `community.docker.docker_image`, with a client certificate from the CA; without one; with one from another CA | pulled; refused; refused |
| The role and the trust task applied with Ansible, then the same three pulls through them | pulled with the host's certificate, refused without one and with a foreign one; a second run of the role changes nothing; the fill password is not in the play output; both containers run with a read-only root, no capabilities, `no-new-privileges`, a process limit of 128 and a memory limit, log no write or permission errors, and serve the filled image after a restart |

## 8. Build order

| Step | Change | Default |
|---|---|---|
| 1 | this page and ADR 1350 | — |
| 2 | `goat-registry` role and the `docker-engine` `certs.d` task (built) | off |
| 3 | renderer: goatnet-level `image_registry` for every pinned image; no outside-registry login on a host whose pins name the registry | unset |
| 4 | the registry image (`goat_registry_image`) as a component of the pin table, so the site bundle carries it | — |
| 5 | `goatbuilder bundle` carries each goatcore image's attestations; goatbuilder fill from upstream and from a bundle, loading the registry image from the bundle first on a goatnet with no route out, with garbage collection of unpinned digests; preflight reads the registry | off |
