# Site bundle: everything a site downloads, gathered before the visit

| Field | Value |
|---|---|
| Status | **Built in part.** Built: `goatbuilder bundle <env> --site <site>` copies every image the site's pins name into one OCI image layout by digest, with crane, refuses a copy that changes a digest, and writes `manifest.json` (build order step 2, the images; GB-455 without crane). Built: `standup --bundle` and `join-node --bundle` load the bundle's images on the hosts before the pre-pull, which then pulls only what the bundle lacked and names each image it fetched; a bundle for another site is refused before phase 1 (GB-458) (steps 3 and 5, the images). The bundle names each image in its layout by its pin, so `docker load` registers it under the digest the pre-pull looks for. Built: every role's packages in one declared variable (`tests/test_role_packages_declared.py`), and every file a role or a playbook goatbuilder runs downloads checked against a digest the repository declares, or by a named verify task after the download (`tests/test_downloads_declare_checksum.py`), the release assets goat-get and goat-docs serve included, each against the digest its role declares for its release tag (build step 1, but for the no-network role test). Built: with `--ubuntu <release>`, the same command writes the package mirror `apt/`: the site's package set (`ops/scripts/bundle-packages.py`) and every dependency, resolved in that release's container, pinned by digest in `ops/goatbuilder/bundle-ubuntu.yaml` (`ops/scripts/bundle-apt.sh`; GB-539 for a release with none, GB-540 without docker). Each package is named in `manifest.json` by its sha256, and each package of the set no source carries is listed as not in the bundle (step 2, the packages from Ubuntu's archive). Built: the set is the site's (`--group <site>_hosts`): a role's list the site switches off, such as tailscale's where `breakglass_tailscale_installed` is not set, is not in it; each other apt source a role installs from (`ops/goatbuilder/apt-sources.yaml`: Docker's, and tailscale's on a site that sets the flag) whose packages are in the set is mirrored under `apt/sources/<name>/`, its key checked against the sha256 the role pins, and a run lists that source only with that key (GB-583) (step 2, the packages from other apt sources). Built: `ops/scripts/bundle-binaries.py --arch amd64|arm64 [--vars <site vars>]` lists each of those downloads for one architecture with its rendered URL and declared digest, the binaries `bin/<sha256>` will hold, and stops naming any download with no declared digest (`tests/test_bundle_binaries.py`). A download the site's variables select none of is unselected, and so is a role's task file included only under a condition those variables make false; with `--preset lite`, a playbook no goatlite runs is unselected, so on a goatlite every download has a declared digest or is unselected. Built: `standup --offline --bundle` compares the bundle with the checkout before phase 1 (section 6) and refuses, naming each item it lacks (GB-548); until the bundle holds packages and binaries, every offline run with a bundle is refused for those two kinds. Built: the same command writes `bin/`: each download `bundle-binaries.py --group <site>_hosts` lists with a declared digest is fetched once per digest, checked against that digest and stored as `bin/<sha256>`. Its address is its rendered URL, or, where the role learns the URL at run time (the goat-get and goat-docs release assets), `bundle_urls`: the addresses the role itself would use, in its order, rendered from the site's variables: the goatnet's release mirror (`goat_release_mirror_base`, `cli/<tag>/<asset>`) when it is set, then the release's asset on GitHub. A fetch that fails at every address refuses the bundle (GB-541), and so do bytes with another digest (GB-542); no manifest is written, and an earlier build's `manifest.json` in the output directory is removed first. A declared download the bundle does not carry is named in the manifest's `not_in_bundle` with its reason: no address is declared for it, or it has no declared digest (`crates/goatbuilder/tests/bundle_binaries.rs`, `tests/test_bundle_binaries.py`; step 2, the binaries). Built: the bundle's own optional signature (ADR 1279 decision 4): `goatbuilder bundle --sign` signs `manifest.json` keylessly with cosign, as the operator, writes `manifest.json.sigstore.json` beside it, checks it as a run will and names the signer; a failed signing leaves the bundle complete and unsigned with no signature file (GB-620); `standup --bundle` and `join-node --bundle` name the signer of a signature that verifies, refuse before phase 1 one that does not (GB-621), and say a bundle with none is unsigned and accepted (section 3; `crates/goatbuilder/tests/bundle_sign.rs`). Built: reading `apt/` and `bin/` during a run (`ops/ansible/standup-bundle-sources.yml`, section 5; #2115, #2144) and step 4, the offline coverage check (#2070). Not built: steps 6 and 7. The artifact is decided in [ADR 1277](../adr/1277-one-signed-site-bundle-is-the-cold-start-artifact.md) and its checking in [ADR 1279](../adr/1279-a-site-bundle-is-checked-item-by-item-against-the-checkout.md) |
| Tracks | [issue 1565](https://github.com/USAREUR-AF/goatcore/issues/1565) (what is wanted) · [issue 1489](https://github.com/USAREUR-AF/goatcore/issues/1489) (build order, item 3) |
| Reads with | [cold-start-designs-reconciled.md](cold-start-designs-reconciled.md) (the earlier mechanisms this folds in) · [goatbuilder-speed.md](goatbuilder-speed.md) (the time budget) · [bootstrap-bundle.md](bootstrap-bundle.md) (the first content list) · [goatbuilder-v1-gate.md](goatbuilder-v1-gate.md) (row C1, group D "Zero-SaaS standup, measured") |

Status words: **measured** (a run produced the number), **built** (the code is
on `main` and something calls it), **designed** (decided here, no code),
**not built**.

## 1. Why

A stand-up starts from a plain operating-system install and downloads what it
needs while it runs. One timed first-site run spent about 9 minutes of its
clock downloading (measured, issue 1565):

| What | Time |
|---|---|
| Every pinned container image, pulled on the site's hosts | 5 min 07 s |
| Operating-system security and kernel updates (the baseline's `full-upgrade`) | 1 min 38 s |
| Packages the roles install | about 2 min |
| A helper binary | 12 s |

Because of the same downloads, a site cannot stand up without internet,
although `standup --offline` exists for the source checkout. A site bundle
moves all of it before the clock: the operator builds it at their desk, and
the run reads from it.

## 2. What a bundle holds

A bundle is built for one goatnet, one site and one architecture. It is a
directory, which may be carried as one `tar` file:

```text
site-bundle-zagros-alpha-amd64/
  manifest.json      every item: kind, name, digest, source, size
  images/            one OCI image layout holding every image the site's pins name
  packages.txt       the site's package set, one per line
  apt/               a partial mirror of the site's Ubuntu release
    dists/noble{,-updates,-security,-backports}/InRelease   copied unchanged from the archive
    dists/.../Packages.xz                         copied unchanged from the archive
    dists/.../{i18n/Translation-en,cnf/Commands-<arch>,dep11/Components-<arch>.yml}.xz
                                                  copied unchanged, where InRelease names them
    pool/...                                      only the .deb files the site needs
    packages.tsv                                  name, version, arch, sha256, pool path of each
    not-in-archive.txt                            each package of the set the release lacks
  bin/<sha256>       each binary a role downloads, named by its digest
```

- **Images** are copied by digest from the pin table, the same list the image
  pre-pull reads today (`ops/scripts/standup-images.py --member <group>`).
  One OCI layout stores each shared layer once. With `GOATBUILDER_IMAGE_CACHE`
  naming a host-wide OCI layout (built; `crates/goatbuilder/src/image_cache.rs`),
  an image whose digest the cache holds whole is copied from it and no registry
  is asked, since a request by digest still counts against a registry's pull
  limit; crane pulls only the rest, which are then added to the cache. A blob is
  used only when its bytes have the digest that names it. Unset, every image is
  pulled. On a goatlite the list is
  `standup-images.py --preset lite` (built): the pinned images, then every
  digest-pinned image the roles of the goatlite's plays run that no pin governs
  (a role default, `group_vars/all.yml`, a template's `default('...')`). The plays
  are the record `crates/goatbuilder/tests/fixtures/goatlite-plays.golden.json`,
  which `crates/goatbuilder/tests/goatlite_plays_unchanged.rs` holds equal to the
  standup plan on both profiles. Against an `image_registry`, a goat image that
  only a role names is not moved to the registry by the renderer, so the list
  leaves it out and names it on stderr; moving it in the renderer is not built.
- **Packages** are the site's declared package set plus every dependency,
  and the release's base system at the archive's versions (section 4). The archive's signed `InRelease` and its `Packages` indexes are
  kept as they are, so the hosts' own `apt` checks the archive's signature and
  each file's digest exactly as it does against the internet. Only the `.deb`
  files the site needs are included; `apt` installs those and has no others.
- **Binaries** are the files a role fetches with `get_url` or the
  `release-file` role, each stored under its digest (built). One whose URL the
  role learns at run time is fetched from the addresses the role would use: the
  goatnet's release mirror, then the release on GitHub.
- **No data, no identity, no secret.** As ADR 1277 decides, a bundle holds
  nothing a site creates. Enrollment bundles and a rebuild's extract stay
  separate.

`manifest.json` also records the checkout commit, the digest of the pin table
it was built from, the Ubuntu release and architecture, and when each `InRelease`
was fetched.

## 3. How a bundle is trusted

This is the change ADR 1279 proposes. Every item is checked against something
the run already trusts, so a bundle needs no signature of its own:

| Item | Checked against |
|---|---|
| An image | its digest in the pin table of the checkout the run uses (the pin table is already signed intent, checked in phase 1) |
| A package | Ubuntu's signed `InRelease`, by the hosts' own `apt` and the archive key the OS ships |
| A binary | the checksum the role declares beside its URL, or the `release-file` verifier for a signed release |

`manifest.json` is an index for people and for the coverage check. Nothing is
trusted because the manifest lists it. A bundle is therefore safe to build at
an operator's desk, copy from another site or carry on a drive, and a changed
or swapped item is refused when it is used.

An operator may still sign the bundle (`goatbuilder bundle --sign`), so that a
person receiving a drive can check who built it. The run does not require that
signature. The public example goatnet's bundle is signed by the release path,
keylessly, as ADR 1277 decided.

**Built:** `--sign` runs `cosign sign-blob` over `manifest.json`, keylessly, as
the operator, and writes the Sigstore bundle `manifest.json.sigstore.json`
beside it. The manifest names every item by its digest, so the signature says
who built that set of items. goatbuilder then checks the signature with its own
Sigstore verifier, as `goatbuilder update` checks a release (the public
instance's trusted root, and the file `GOATBUILDER_UPDATE_TRUSTED_ROOT` names),
holds the signer to no expected identity and prints who signed and the
issuer that vouched for them. A signing that fails or does not verify leaves no
signature file, and the bundle complete and unsigned (GB-620, GB-621). A run
with `--bundle` checks a signature that is there before phase 1: it names the
signer, or refuses the run when it does not verify (GB-621). A bundle with no
signature is accepted, and the run says it is unsigned. Not built: the release
path's signed bundle of the public example goatnet.

**Prerequisite.** Every binary a role downloads declares its checksum or goes
through `release-file`; the bundle build refuses one that doesn't and names
its task.

## 4. The package set

The node seed already names each machine class's packages in
`ops/goatbuilder/node-classes.yaml`: `packages` outright, and `package_lists`
naming a role's own default list (`role:variable`), so the seed cannot drift
from the role. The bundle uses the same mechanism, extended to every role a
stand-up or a join runs:

1. **Declared per role.** Each role that installs a package lists it in one
   default variable (`<role>_packages`), and its task installs from that
   variable. A role installs nothing it does not list.
2. **Resolved on the builder** (built). `ops/scripts/bundle-packages.py`
   collects the lists of every role a playbook goatbuilder runs applies, with
   the roles those depend on or include, and the node classes' packages. With
   the site's variables (`--group <site>_hosts`, as `goatbuilder bundle` runs
   it, or `--vars`), a role's list is left out when every task that uses it is
   gated on a condition those variables make false, in the task, a block
   around it or the include of its task file: the site never installs it.
   Tailscale is such a list: only `breakglass-node` installs it, under
   `breakglass_tailscale_installed`, which defaults to false and which no
   goatlite sets. The result is the bundle's `packages.txt`. `goatbuilder bundle --ubuntu
   <release>` computes the dependencies in a clean container of that release
   and the site's architecture (`ops/scripts/bundle-apt.sh`:
   `apt-get install --download-only` against an empty package cache and an
   empty dpkg status, so the dependencies of a package already in the image
   are fetched too). The release's base system, every package installed in
   its image, is resolved with the set at the archive's versions: a host
   already has those packages at older versions, nothing declares them, and a
   package whose libraries are newer than the host's needs its Essential
   packages (`util-linux`, `bsdutils`) upgraded to match. apt checks each file against the indexes it checked
   against `InRelease`. The files that command downloads are the bundle's
   `pool/`; each `Packages.xz` is the archive's own, checked against the
   sha256 its `InRelease` gives, and so is each component's
   `i18n/Translation-en`, `cnf/Commands-<arch>` and `dep11/Components-<arch>.yml`
   that `InRelease` names: a server's `apt-get update` reads them (Translation-en
   always, the other two through `command-not-found` and `appstream`, which
   Ubuntu's server image and the goatlite image have), and the update fails
   without them (built). The other apt sources a role installs from
   are declared in `ops/goatbuilder/apt-sources.yaml` (built): Docker's, for
   `docker-engine`'s list, and tailscale's, for `breakglass-node`'s, each with
   its URI, suite, components, key URL, the role variable that pins the key's
   sha256 and the role's package list. Each source whose list is in the site's
   set (`bundle-packages.py --sources`) is mirrored too: its key is downloaded
   and checked against the role's pin, a key with other bytes stops the build
   before anything is written, and apt checks the source's `InRelease`
   against that key. Its files go under `apt/sources/<name>/` as the source
   published them, with the key at `apt/sources/<name>/key.asc` or `key.gpg`,
   and the manifest names each such source (`apt_sources`: name, URI, suite,
   components, key sha256 and key path). A package no source carries is
   listed in `apt/not-in-archive.txt` and in the manifest as not in the
   bundle.
3. **Checked by a test with no network.** A CI test applies each role to a
   container of the release with the network switched off and only the
   bundle's `apt/` as a package source. A role that installs a package it did
   not declare fails, by name. That test is what keeps the declarations true.

   **Built in part**: `ops/ci/check-roles-install-offline.py` (the
   site-bundle-no-network workflow, `tests/test_roles_install_offline.py`)
   mirrors the package set and installs each declared list, a role's package
   variable or a node class's packages, in its own container with no network
   and the mirror as the only package source; a list that does not install
   fails, by name, and a package the Ubuntu archive does not carry is named and
   left out. Not built: applying each whole role offline, which is what catches
   a package a role installs without declaring it.

## 5. Where the bundle sits during a run

- **The controller** (the operator's machine) holds the bundle. `standup
  --bundle <path>` names it; a `site-bundle-*` directory beside the checkout
  is found without the flag.
- **Images** are copied to each host that runs them, over the run's existing
  SSH connection, and loaded by digest (`docker load` of an OCI archive). The
  image pre-pull step does this in place of `docker pull`; with no bundle it
  pulls as it does today. Where the site declares a site cache, the cache is
  filled from the bundle once and the other hosts read from the cache
  (ADR 1277 decision 6).
- **Packages**: the bundle's `apt/` directory is copied to the host for the
  run and added as the first package source (`file:` URI). The internet
  sources stay listed after it unless the run is offline. The source is
  removed when the run ends, so the host's normal sources are unchanged
  afterwards. Each other source the bundle mirrors (`apt/sources/<name>/`) is
  listed with its own key (built: `ops/ansible/standup-bundle-sources.yml`),
  and only when this checkout's `ops/scripts/bundle-packages.py --group
  <target> --sources` declares it and the bundle's key has the sha256 the
  role pins: apt installs that source's packages as root once they check
  against the key. A source not declared, without a key, or with another key
  stops the run before the host is changed (GB-583). `docker-engine` takes
  Docker's packages from the bundle when the bundle's apt source on the node
  lists its mirror of Docker's source: it then downloads no key, lists no
  internet source and refreshes no apt cache. Otherwise, offline or not, it
  adds Docker's internet source, and where neither supplies docker-ce it
  refuses with GB-591 before the install, naming both (built:
  `ops/ansible/roles/docker-engine/tasks/source.yml`, tested in
  `tests/test_docker_engine_source.py`). `breakglass-node` skips tailscale's
  internet source offline. `tests/test_standup_bundle_apt_sources.py` checks
  every task of both roles that names an internet address.
- **Binaries** are copied from `bin/` to the path the role expects (built:
  `ops/ansible/standup-bundle-sources.yml` reads the manifest's items of kind
  `binary` and puts each `bin/<hex>` at its `dest`, under it by name when `dest`
  ends in `/`, with the host's own values put into the path). That name is the
  declared download's file name, the last segment of its URL; an item that
  names another, such as one holding `/` or `..`, is refused (GB-571). The manifest is
  not trusted for what to place: an item is placed only when this checkout's
  `ops/scripts/bundle-binaries.py --group <target>` declares, on amd64 or arm64,
  a download with the same dest and the same digest, and the item's source is
  `bin/<that hex>`. An item no declared download matches is refused (GB-570),
  and so is one whose dest or digest matches a declaration but not both
  (GB-571). Before anything is put in place, each file's sha256 is checked
  against its item (GB-571); a dest naming a value the host lacks (GB-572) or a
  missing manifest (GB-458) also stops the run, and every refusal comes before
  the first file is placed. The role checks
  the checksum again as it does after a download. Each declared download names its checksum
  and does not force the download, so a file in place is not fetched again
  (`tests/test_standup_bundle_downloads.py`).
  That path is never under `/tmp` (built: `tests/test_declared_downloads_outside_tmp.py`
  checks every declared download), because the baseline reboot or a tmpfs `/tmp`
  would empty it before the role runs.
- Anything the bundle lacks is fetched as today. The run's result lists each
  such item, by kind and name, so the next bundle can include it.

`join-node` takes the same `--bundle` and reads it the same way, for the one
host it adds.

## 6. Offline runs and staleness

- **`standup --offline --bundle <path>`** compares the bundle with the run
  before phase 1: every image digest the site's pins name, every declared
  package and every declared binary. If anything is missing, it refuses before
  touching a host and lists each missing item (GB-548). The writer and this
  check learn what the site needs from the checkout's own scripts
  (`bundle-binaries.py`, `bundle-packages.py`, `standup-images.py`); one that
  fails or prints no list stops the verb with what it printed (GB-587), such as a
  Python package it imports that is not installed. **Built**: images by
  digest in the bundle's layout; each download `ops/scripts/bundle-binaries.py`
  lists with a declared digest as `bin/<sha256>` with those bytes, and as a
  manifest item of kind `binary` with that digest and the role's `dest`, which
  the run puts it at; a bundle with no manifest is refused before this, with
  GB-458 (a download
  with no declared digest is missing, since no bundle can carry it; on a
  goatlite the list is `--preset lite`, so a playbook no goatlite runs is not
  asked for, and it reads the value set phase 1's render will write
  (`goatlite-render.py` `vars_yml` over `goatlite.yaml`) while
  `group_vars/<site>_hosts/vars.yml` is not there yet: a bundle built before
  the first run then carries only the downloads that run declares, with each
  dest rendered with the site's values, so the run does not refuse an item it
  turned off, such as goat-docs or goat-get (GB-570; built,
  `tests/test_bundle_binaries.py`)); each
  package of the declared set the bundle was built from (`packages.txt`) as a
  mirrored item whose file is in `apt/pool`, a package the build left out
  (`not_in_bundle`) or a bundle with no package mirror being missing. Test:
  `crates/goatbuilder/tests/bundle_offline_coverage.rs`.
- **Against the pins.** A pin changed after the bundle was built is a missing
  item: an online run fetches it and names it, and an offline run refuses.
  Nothing is compared by date for images; the digest decides.
- **Against the package archive.** A bundle's packages are as current as its
  `InRelease` fetch. An online run with an older bundle installs from it and
  then takes any newer security updates from the internet, as today. An
  offline run prints the age of the bundle's package indexes in its result.
- **Size.** Not measured. `goatbuilder bundle` prints the total and the size
  per kind, and the first build's figures are recorded here. The image half
  is bounded by the pin table and is expected to be most of it.

## 7. The operating-system image

The 1 min 38 s of `full-upgrade` happens because the base image is older than
the archive's updates. The documented base image (the cloud image or the node
seed's install) records when its packages were last upgraded in
`/etc/goat/image-upgraded-at`. The baseline phase skips `full-upgrade` when
that file is younger than `baseline_upgrade_max_age_days` (default 7, one
week of Ubuntu security updates) and says so in its output. An older image, or
one without the file, is upgraded as today. With a bundle, the upgrade reads
the bundle's packages first, so an offline run upgrades to the bundle's date.

## 8. Build order

Each step is one pull request with a test that fails without it.

| Order | Step | Test |
|---|---|---|
| 1 | Every role's packages in one declared variable; every downloaded binary with a checksum (built: `tests/test_role_packages_declared.py`, `tests/test_downloads_declare_checksum.py`) | the no-network role test (section 4), and a check that every `get_url` carries a checksum |
| 2 | `goatbuilder bundle <env> --site <site>`: images, packages, binaries, manifest (images, manifest, the packages from Ubuntu's archive and from the other apt sources in `ops/goatbuilder/apt-sources.yaml` built: `crates/goatbuilder/src/bundle.rs`, `ops/scripts/bundle-apt.sh`, `tests/test_bundle_apt.py`, `tests/test_standup_bundle_apt_sources.py`, `tests/bundle_images.rs`, `crates/goatbuilder/tests/bundle_packages.rs`, `tests/test_bundle_packages.py`; the list of binaries per architecture built: `ops/scripts/bundle-binaries.py`) | a bundle built from the example goatnet holds every pinned digest, and its packages install in a container with no network |
| 3 | `standup --bundle`: the pre-pull loads from it, the package source, the binaries, and the result's list of fetched items (images and the fetched list built: `ops/ansible/standup-image-pull.yml`, `crates/goatbuilder/src/standup.rs`, `ops/scripts/goat-standup.sh`; the binaries in place built: `ops/ansible/standup-bundle-sources.yml`) | a stand-up rehearsal with a bundle missing one image names that image as fetched |
| 4 | `standup --offline --bundle` refuses an incomplete bundle before phase 1 | a bundle with one image removed is refused, naming it, with no host touched |
| 5 | `join-node --bundle` (images built: `crates/goatbuilder/src/joinnode.rs`, phase 13's first step) | as step 3, for one joined host |
| 6 | The image's upgrade stamp and the baseline's skip | a fresh stamp skips `full-upgrade`; an old one or none does not |
| 7 | The proof: the founder VM harness passes with the VMs' network cut after the bundle is built | the harness pass itself; the time saved is read from its timings file against a pass without a bundle |

When step 3 is built, the earlier producers listed in
[cold-start-designs-reconciled.md](cold-start-designs-reconciled.md)
(`ops/bootstrap/publish-containers.sh`, `ops/scripts/goat-image-bundle-build.sh`
and `goat-image-import.sh`) are folded into `goatbuilder bundle`, as ADR 1277
requires.
