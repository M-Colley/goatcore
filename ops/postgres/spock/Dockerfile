# syntax=docker/dockerfile:1.7
#
# Spock-enabled PostgreSQL 16 for the goat multi-site mesh.
#
# Upstream base: ghcr.io/pgedge/pgedge-postgres:16-spock5-minimal
#   - multi-arch (linux/amd64 + linux/arm64)
#   - ships PG 16.15 + Spock 5.0.11
#   - PostgreSQL License, free for self-hosted use
#
# PINNED BY DIGEST, and it was not before. `16-spock5-minimal` is a FLOATING tag
# that pgEdge re-points on every release — it moved to 16.14/spock-5.0.11 on
# and to 16.15/spock-5.0.11 . A floating base means the
# image, and every test of it, changes with no commit here: this workflow was
# green and red with nothing in between touching
# ops/postgres/spock or the workflow. Same class as a vulnerability database
# turning a green check red overnight — the fix is to make the input a fact we
# committed. Digest pins are the F-245 discipline used for every other image in
# this repo; the base had escaped it.
#
# Bump procedure: list the published versions and take the one currently tagged
# 16-spock5-minimal, then update BOTH the digest and the version comment above.
#   gh api --paginate /orgs/pgedge/packages/container/pgedge-postgres/versions \
#     -q '.[]|select((.metadata.container.tags//[])|join(",")|test("16.*spock5.*minimal"))
#         |"\(.updated_at)\t\(.name)\t\((.metadata.container.tags//[])|join(","))"'
#
# We overlay:
#   - postgresql.conf tuned for Spock logical replication
#   - pg_hba.conf template allowing mesh-overlay IPs (site-specific entries
#     are rendered in by Ansible at deploy time; the image ships a safe default)
#   - SQL init scripts that create the Netbird databases and load the Spock
#     extension in each replicated DB. Role creation + Spock subscriptions
#     are driven by Ansible at runtime, not baked into the image.

# --- contrib package source ----------------------------------------------
# The contrib RPM comes from one of two stages, chosen by CONTRIB_FROM:
#   cache   (default) a bridge while dnf.pgedge.com does not serve: the package
#           is copied out of our last good published image, pinned by digest
#           below, only after it is tied back to pgEdge. The installed header's
#           signature is checked against pgEdge's RPM signing key, committed as
#           build/pgedge-rpm-packages.asc and pinned by its primary fingerprint
#           (PGEDGE_RPM_KEY_FPR), never against a key in that image's rpmdb
#           (build/rpm-header-sig.py: rpm 4.16 does not check a signature made
#           by a signing subkey, which pgEdge uses, so gpg checks it). Then
#           rpm -V checks every file against the digests in that signed header,
#           and the package is rebuilt into an RPM with rpmrebuild (EPEL, pinned
#           below) reproducibly: the main stage installs it only when its sha256
#           matches the pin. No step reaches dnf.pgedge.com.
#   pgedge  the pgedge repo the base enables, by exact version-release, with
#           dnf's own signature check. It replaces the bridge: once
#           dnf.pgedge.com serves again, CONTRIB_FROM goes back to pgedge, and
#           the cache stage, its pins, the key file and the side-b offline build
#           (.github/workflows/postgres-spock.yml) are removed in that change.
# The key file was exported from pgEdge's base image below (its rpmdb's
# gpg-pubkey-b212ddac); compare it with https://dnf.pgedge.com/keys/pgedge-rsa.pub
# when that serves. A new rpmrebuild release, or a new contrib, means new RPM
# pins: the cache stage prints the header digest when it differs, and
#   docker buildx build --platform linux/<arch> --target contrib-cache \
#     --output type=local,dest=<dir> ops/postgres/spock && sha256sum <dir>/rpm/*.rpm
# gives the RPM's (once per architecture).
ARG CONTRIB_FROM=cache
ARG CONTRIB_CACHE_IMAGE=ghcr.io/usareur-af/postgres-spock@sha256:6c37ed66bab3ac2a8c1087b88a29eeff141876125852d2f2a06a0c6c0c499b92

FROM ${CONTRIB_CACHE_IMAGE} AS contrib-cache
ARG TARGETARCH
ARG POSTGRES_CONTRIB_VERSION=16.15
ARG PGEDGE_CONTRIB_RELEASE=1.el9
ARG CONTRIB_HEADER_SHA256_X86_64=dcc7ef29cf47843dfa2e617eb2f63338bfe828a1b5b496cddcfff6862e512930
ARG CONTRIB_HEADER_SHA256_AARCH64=8dcc2057899c58af4ee9a8c4c8d7e9c59d5ab3dba01c83c1579af6c586060808
ARG PGEDGE_RPM_KEY_FPR=1D4C01A20C2A2C8748ED992D947BF4EFB212DDAC
ARG RPMREBUILD_NEVRA=rpmrebuild-2.21-1.el9
USER root
RUN --mount=type=bind,source=build/spec-installed-files.sh,target=/tmp/spec-installed-files.sh \
    --mount=type=bind,source=build/rpm-header-sig.py,target=/tmp/rpm-header-sig.py \
    --mount=type=bind,source=build/pgedge-rpm-packages.asc,target=/tmp/pgedge-rpm-packages.asc \
    set -eu \
 && case "${TARGETARCH:-amd64}" in \
      amd64) HDR=$CONTRIB_HEADER_SHA256_X86_64 ;; \
      arm64) HDR=$CONTRIB_HEADER_SHA256_AARCH64 ;; \
      *) echo "Unsupported TARGETARCH: $TARGETARCH"; exit 1 ;; \
    esac \
 && pkg="pgedge-postgresql16-contrib-${POSTGRES_CONTRIB_VERSION}-${PGEDGE_CONTRIB_RELEASE}" \
 && rpm -q "$pkg" \
 && got=$(rpm -q --qf '%{SHA256HEADER}' "$pkg") \
 && { [ "$got" = "$HDR" ] || { echo "contrib cache: $pkg header sha256 is $got, pinned $HDR"; exit 1; }; } \
 && python3 /tmp/rpm-header-sig.py "$pkg" /tmp/pgedge-rpm-packages.asc "$PGEDGE_RPM_KEY_FPR" \
 && rpm -V "$pkg" \
 && dnf install -y --setopt=logdir=/tmp/dnf-log --setopt='*.countme=0' --disablerepo='pgedge*' "$RPMREBUILD_NEVRA" \
 && printf '%s\n' '%use_source_date_epoch_as_buildtime 1' '%clamp_mtime_to_source_date_epoch 1' \
      '%_buildhost reproducible' '%source_date_epoch_from_changelog 0' > /root/.rpmmacros \
 && mkdir /rpm \
 && HOME=/root SOURCE_DATE_EPOCH=1700000000 rpmrebuild --batch --directory=/tmp/rebuilt \
      --change-spec-files=/tmp/spec-installed-files.sh "$pkg" \
 && mv /tmp/rebuilt/*/"$pkg".*.rpm /rpm/ \
 && ls -l /rpm

FROM ghcr.io/pgedge/pgedge-postgres:16-spock5-minimal@sha256:676baa1c1b2234eced313d3bb9a4cb768bf217d90885b03eaf3d27fc283abac6 AS contrib-pgedge
USER root
RUN mkdir /rpm

FROM contrib-${CONTRIB_FROM} AS contrib

FROM ghcr.io/pgedge/pgedge-postgres:16-spock5-minimal@sha256:676baa1c1b2234eced313d3bb9a4cb768bf217d90885b03eaf3d27fc283abac6

# Baked config lives at /etc/postgresql/. The upstream entrypoint doesn't use
# this path by default — docker-compose passes `-c config_file=...` so this
# file is picked up instead of the one created by initdb inside PGDATA.
COPY conf/postgresql.conf /etc/postgresql/postgresql.conf
COPY conf/pg_hba.conf     /etc/postgresql/pg_hba.conf

# Runs once on first boot via the upstream postgres entrypoint.
COPY init/ /docker-entrypoint-initdb.d/

# --- pgBackRest ------------------------------------------------------------
# Baked in so the binary survives container recreates (e.g. image pin bumps)
# and so postgres-a does not need PGDG network reachability at runtime — a
# hard requirement for DDIL/disconnected deployments (Orin sites).
#
# pgBackRest is NOT in EPEL 9; PGDG is the canonical source. The role at
# ops/ansible/roles/pgbackrest still ships the dnf-install tasks as a
# safety-net — they are gated on `command -v pgbackrest` and become no-ops
# when the binary is already present.
USER root
# Direct RPM install from PGDG — pinned version, HTTPS-authenticated transport,
# no repo config needed. Dependencies (libyaml, libxml2 etc.) resolve from the
# already-enabled Rocky baseos/appstream repos which have their own GPG chain.
# Multi-arch: TARGETARCH is set by buildx (amd64/arm64) — map to dnf arch name.
#
# Bump procedure: list https://download.postgresql.org/pub/repos/yum/common/redhat/rhel-9-x86_64/
# and pick the latest `pgbackrest-X.Y.Z-1PGDG.rhel9.<minor>.<arch>.rpm` entry.
# Two moving parts: PGBACKREST_VERSION (semver) AND PGBACKREST_RHEL_SUFFIX
# (PGDG's downstream rhel-minor tag — they used to publish under bare
# `rhel9` and as of mid-2026 switched to `rhel9.8` once Rocky 9.8 landed
# upstream; older RPMs aged off the active stream, so a bare `rhel9` URL
# now 404s for every version. The same happened again with `rhel9.9`:
# 2.58.0 under `rhel9.8` was removed and only `rhel9.9` builds are listed.
# If a future PGDG bump moves to `rhel9.10` or similar, change the suffix
# here).
#
# Before a bump, read pgBackRest's release notes for every version in
# between for changes to the commands the roles run. 2.59.0: only restore
# may run as root by default; every docker exec of pgbackrest runs as the
# image's USER postgres (set at the end of this file) or with -u postgres.
# 2.60.0: restore errors and expire refuses on an invalid page checksum;
# these clusters are created without data checksums, so neither applies.
#
# Both dnf RUNs below build to the same bytes from the same tree. dnf writes
# its logs to /tmp/dnf-log, which is removed; countme is off, so dnf neither
# reports to the Rocky mirror's weekly user count nor rewrites the per-repo
# countme window file; the ldconfig aux-cache (inode
# and ctime of every library) is removed and rebuilt by the next ldconfig;
# and build/pin-install-time.py, mounted for the RUN only, sets the install
# time rpm and dnf record for the new packages to SOURCE_DATE_EPOCH (or, when
# a build passes none, to the base image's newest install time).
ARG TARGETARCH
ARG PGBACKREST_VERSION=2.60.1
ARG PGBACKREST_RHEL_SUFFIX=rhel9.9
# From 2.60 PGDG builds pgBackRest against its own libssh2 (pgdg-libssh2),
# published next to it in the same directory and not in any enabled repo,
# so it is installed from the same directory in the same transaction.
ARG PGDG_LIBSSH2_VERSION=1.11.1
# Both RPMs are fetched, then checked before dnf sees them, and a mismatch
# fails the build:
#   1. sha256sum -c against the digests pinned here, one per architecture;
#   2. rpm --checksig against PGDG's signing key for that architecture,
#      itself fetched and checked against its pinned digest, and imported
#      into a throwaway rpm database (the image's keyring is not changed).
# A bump updates the version ARGs above AND these digests: download each
# RPM for both architectures and take its sha256sum. PGDG signs x86_64 with
# key 08b40d20 (PGDG-RPM-GPG-KEY-RHEL) and aarch64 with key b9738825
# (PGDG-RPM-GPG-KEY-AARCH64-RHEL).
ARG PGBACKREST_SHA256_X86_64=dc3e6ef54c02f1bb8ceb0eacc4c3fa04312a000baf884fca585ef3a76955b500
ARG PGBACKREST_SHA256_AARCH64=3d0350bee21b9b0149bac0f7cf82f0f40c66a842b46604cedfba0440ab3406f3
ARG PGDG_LIBSSH2_SHA256_X86_64=14e53249dfd8f8fe82b9bd86695f78e707cc26a40b3d4926cb55f3e010db639d
ARG PGDG_LIBSSH2_SHA256_AARCH64=1086f9514fd9257a57e96efd51f203b76e3f9981c6bdee330e16515688c3662a
ARG PGDG_KEY_SHA256_X86_64=a70c9527426017d00fa4e6f9d2941d515357a27a7be82e155248ece53bbe5453
ARG PGDG_KEY_SHA256_AARCH64=cc506fa92aa97e8e58f88551a2ec99a61d9d603f7f2c1ae0c06191f58c29979f
ARG SOURCE_DATE_EPOCH
RUN --mount=type=bind,source=build/pin-install-time.py,target=/tmp/pin-install-time.py \
    set -eu \
 && case "${TARGETARCH:-amd64}" in \
      amd64) RPM_ARCH=x86_64; KEY=PGDG-RPM-GPG-KEY-RHEL; \
             KEY_SHA=$PGDG_KEY_SHA256_X86_64; BR_SHA=$PGBACKREST_SHA256_X86_64; SSH_SHA=$PGDG_LIBSSH2_SHA256_X86_64 ;; \
      arm64) RPM_ARCH=aarch64; KEY=PGDG-RPM-GPG-KEY-AARCH64-RHEL; \
             KEY_SHA=$PGDG_KEY_SHA256_AARCH64; BR_SHA=$PGBACKREST_SHA256_AARCH64; SSH_SHA=$PGDG_LIBSSH2_SHA256_AARCH64 ;; \
      *) echo "Unsupported TARGETARCH: $TARGETARCH"; exit 1 ;; \
    esac \
 && base="https://download.postgresql.org/pub/repos/yum/common/redhat/rhel-9-${RPM_ARCH}" \
 && ssh_rpm="pgdg-libssh2-${PGDG_LIBSSH2_VERSION}-1PGDG.${PGBACKREST_RHEL_SUFFIX}.${RPM_ARCH}.rpm" \
 && br_rpm="pgbackrest-${PGBACKREST_VERSION}-1PGDG.${PGBACKREST_RHEL_SUFFIX}.${RPM_ARCH}.rpm" \
 && mkdir /tmp/pgdg && cd /tmp/pgdg \
 && curl -fsSL --proto '=https' -o "$KEY" "https://download.postgresql.org/pub/repos/yum/keys/$KEY" \
 && curl -fsSL --proto '=https' -o "$ssh_rpm" "$base/$ssh_rpm" \
 && curl -fsSL --proto '=https' -o "$br_rpm" "$base/$br_rpm" \
 && printf '%s  %s\n' "$KEY_SHA" "$KEY" "$SSH_SHA" "$ssh_rpm" "$BR_SHA" "$br_rpm" | sha256sum -c - \
 && rpm --dbpath /tmp/pgdg/db --initdb \
 && rpm --dbpath /tmp/pgdg/db --import "$KEY" \
 && rpm --dbpath /tmp/pgdg/db --checksig "$ssh_rpm" "$br_rpm" \
 && cd / \
 && mark=$(python3 /tmp/pin-install-time.py mark) \
 && dnf install -y --setopt=logdir=/tmp/dnf-log --setopt=*.countme=0 --disablerepo='pgedge*' "/tmp/pgdg/$ssh_rpm" "/tmp/pgdg/$br_rpm" \
 && rm -rf /tmp/pgdg \
 && mkdir -p /etc/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest \
 && chown -R postgres:postgres /var/log/pgbackrest /var/spool/pgbackrest /etc/pgbackrest \
 && dnf clean all --setopt=logdir=/tmp/dnf-log \
 && rm -rf /var/cache/dnf /tmp/dnf-log /var/cache/ldconfig/aux-cache \
 && python3 /tmp/pin-install-time.py pin "$mark" \
 && rpm -q pgbackrest pgdg-libssh2

# --- Postgres contrib extensions (Block 21C — added) -----------
# Ory Kratos's migrations require pg_trgm + btree_gin (full-text indexes on
# identity_credential_identifiers). The pgedge-postgres-minimal base ships
# with PG16 binaries but does NOT bundle the contrib extensions. Adding the
# pgEdge-built contrib RPM here ensures Kratos + Hydra can run on the same
# postgres-spock cluster as netbird-mgmt — preserving the architectural
# pattern (Spock multi-master, pgBackRest paired-stanza, active-active over
# Router-A/B) for identity state without forking a separate Postgres image.
#
# The package is pgEdge's pgedge-postgresql16-contrib (provides
# postgresql16-contrib), by exact version-release, from the contrib stage at
# the top (CONTRIB_FROM: our cache by default, or the pgedge repo). Its
# dependencies (perl and friends from Rocky appstream/baseos) resolve from the
# Rocky repos as they stand; the pgedge repo is disabled for the cache path.
# PGDG's community contrib cannot stand in: it requires PGDG's own
# postgresql16-libs release, which pgEdge's libs package does not provide.
# Bump both ARGs with the base (see header): the contrib must match the
# server's minor.
ARG CONTRIB_FROM=cache
ARG POSTGRES_CONTRIB_VERSION=16.15
ARG PGEDGE_CONTRIB_RELEASE=1.el9
ARG CONTRIB_RPM_SHA256_X86_64=7bb6d4dcaaf8738b80dfc08f7bd3efd50a2b4866a2c06abf7af9555f74089333
ARG CONTRIB_RPM_SHA256_AARCH64=87a24645484d1eb91a64700ed95c7e4ad508791ad3b2dde22f98733c02eda08a
RUN --mount=type=bind,source=build/pin-install-time.py,target=/tmp/pin-install-time.py \
    --mount=type=bind,from=contrib,source=/rpm,target=/tmp/contrib \
    set -eu \
 && case "${TARGETARCH:-amd64}" in \
      amd64) RPM_ARCH=x86_64; RPM_SHA=$CONTRIB_RPM_SHA256_X86_64 ;; \
      arm64) RPM_ARCH=aarch64; RPM_SHA=$CONTRIB_RPM_SHA256_AARCH64 ;; \
      *) echo "Unsupported TARGETARCH: $TARGETARCH"; exit 1 ;; \
    esac \
 && pkg="pgedge-postgresql16-contrib-${POSTGRES_CONTRIB_VERSION}-${PGEDGE_CONTRIB_RELEASE}" \
 && mark=$(python3 /tmp/pin-install-time.py mark) \
 && case "$CONTRIB_FROM" in \
      cache) cp "/tmp/contrib/$pkg.$RPM_ARCH.rpm" /tmp/ \
          && printf '%s  %s\n' "$RPM_SHA" "/tmp/$pkg.$RPM_ARCH.rpm" | sha256sum -c - \
          && dnf install -y --setopt=logdir=/tmp/dnf-log --setopt=*.countme=0 --disablerepo='pgedge*' "/tmp/$pkg.$RPM_ARCH.rpm" \
          && rm -f "/tmp/$pkg.$RPM_ARCH.rpm" ;; \
      pgedge) dnf install -y --setopt=logdir=/tmp/dnf-log --setopt=*.countme=0 "$pkg" ;; \
      *) echo "CONTRIB_FROM must be cache or pgedge, not $CONTRIB_FROM"; exit 1 ;; \
    esac \
 && dnf clean all --setopt=logdir=/tmp/dnf-log \
 && rm -rf /var/cache/dnf /tmp/dnf-log /var/cache/ldconfig/aux-cache \
 && python3 /tmp/pin-install-time.py pin "$mark" \
 && ls /usr/pgsql-16/share/extension/ | grep -E "^(pg_trgm|btree_gin)\.control$" \
   || (echo "FATAL: contrib extensions not present after install" && exit 1)

# Same-release OS fixes. Keep the database, extensions, backup tool and
# OpenSSL provider packages unchanged; a dependency requiring them fails here.
# The fixes come from Rocky's archive of the base's own release (9.8), not
# from the live mirror: once a newer point release ships, the live mirror
# serves only that release's packages, so these exact versions are no longer
# found there. The archive keeps every release's packages, signed with the
# same Rocky key the base already holds, and gpgcheck stays on.
ARG ROCKY_RELEASE=9.8
RUN --mount=type=bind,source=build/pin-install-time.py,target=/tmp/pin-install-time.py \
    set -eu \
 && set -- \
      ca-certificates-2026.2.92_v9.0.319-90.3.el9_8 \
      expat-2.5.0-6.el9_8.7 \
      gdb-gdbserver-16.3-3.1.el9_8 \
      gzip-1.12-2.el9_8 \
      libevent-2.1.13-1.el9_8 \
      libxml2-2.9.13-14.el9_8.5 \
      pcre2-10.40-7.el9_8 \
      pcre2-syntax-10.40-7.el9_8 \
      python-unversioned-command-3.9.25-7.el9_8.6 \
      python3-3.9.25-7.el9_8.6 \
      python3-libs-3.9.25-7.el9_8.6 \
      sqlite-libs-3.34.1-11.el9_8 \
      vim-minimal-2:8.2.2637-26.el9_8.23 \
 && mark=$(python3 /tmp/pin-install-time.py mark) \
 && dnf upgrade -y --setopt=logdir=/tmp/dnf-log --setopt='*.countme=0' \
      --setopt=install_weak_deps=False --disablerepo='*' \
      --repofrompath="rocky-vault-baseos,https://dl.rockylinux.org/vault/rocky/${ROCKY_RELEASE}/BaseOS/\$basearch/os/" \
      --repofrompath="rocky-vault-appstream,https://dl.rockylinux.org/vault/rocky/${ROCKY_RELEASE}/AppStream/\$basearch/os/" \
      --enablerepo='rocky-vault-*' \
      --setopt='rocky-vault-*.gpgcheck=1' \
      --setopt='rocky-vault-*.gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-Rocky-9' \
      --exclude='pgedge*' --exclude='postgresql*' --exclude='spock*' \
      --exclude='pgbackrest*' --exclude='openssl*' "$@" \
 && rpm -q -- "$@" \
 && dnf clean all --setopt=logdir=/tmp/dnf-log \
 && rm -rf /var/cache/dnf /tmp/dnf-log /var/cache/ldconfig/aux-cache \
 && python3 /tmp/pin-install-time.py pin "$mark"

# --- A name for spire-server's uid ----------------------------------------
# spire-server runs as uid 1000 and signs in to postgres-a over the shared
# Unix socket with peer authentication. Peer authentication looks the peer's
# uid up in this image's /etc/passwd and refuses a uid with no entry, so the
# image carries a name for uid 1000: spire-server, in its own group (gid
# 61000, because gid 1000 here is postgres's group), with no home and no
# shell. No process in this image runs as it. pg_ident.conf maps that name
# to the spire role. Fixed lines rather than useradd, which would stamp the
# build date into /etc/shadow and make the image differ from day to day.
RUN set -eu \
 && if getent passwd 1000 >/dev/null || getent passwd spire-server >/dev/null \
       || getent group 61000 >/dev/null || getent group spire-server >/dev/null; then \
      echo "uid 1000, gid 61000 or the name spire-server is already taken in the base image" >&2; exit 1; \
    fi \
 && echo 'spire-server:x:61000:' >> /etc/group \
 && echo 'spire-server:!::' >> /etc/gshadow \
 && echo 'spire-server:x:1000:61000::/nonexistent:/usr/sbin/nologin' >> /etc/passwd \
 && echo 'spire-server:!*:::::::' >> /etc/shadow \
 && test "$(getent passwd 1000)" = 'spire-server:x:1000:61000::/nonexistent:/usr/sbin/nologin'

# --- F-044 — scrub baked PGDATA ------------------------------------------
# The pgedge-postgres base image ships /var/lib/pgsql/16/data already
# populated from build-time setup. Docker named-volume first-mount
# auto-copies image contents into the new volume; the upstream postgres
# entrypoint then sees a non-empty PGDATA, prints "Database directory
# appears to contain a database; Skipping initialization", skips initdb
# entirely, and POSTGRES_PASSWORD env is silently ignored. Every consumer
# of postgres-spock then crash-loops in management-a / kratos / hydra
# with `password authentication failed for user "postgres"` until the
# operator manually ALTER USERs the password.
#
# Scrubbing the data dir at build time forces upstream initdb to run on
# first volume mount, which applies POSTGRES_PASSWORD properly and
# executes /docker-entrypoint-initdb.d/ scripts (our init/ overlay).
#
# See docs/findings/F-044-pgedge-postgres-baked-data-dir.md for the full
# mechanism + reproducer + the F-006 distinction (post-init restart timing
# vs initdb being skipped entirely).
RUN set -eu \
 && rm -rf /var/lib/pgsql/16/data \
 && mkdir -p /var/lib/pgsql/16/data \
 && chown postgres:postgres /var/lib/pgsql/16/data \
 && chmod 0700 /var/lib/pgsql/16/data

USER postgres

# --- The Unix socket's map ------------------------------------------------
# pg_hba.conf signs local connections in by peer through the postgres-a-local
# map. goat-pg-local-ident keeps that map's lines for postgres and root in
# $PGDATA/pg_ident.conf, on a new data directory before the init files run and
# on every later start, then hands over to the base image's entrypoint.
# Setting ENTRYPOINT clears the base image's CMD; it is set again to the same.
COPY --chmod=0755 build/goat-pg-local-ident /usr/local/bin/
ENTRYPOINT ["/usr/local/bin/goat-pg-local-ident"]
CMD ["postgres"]
