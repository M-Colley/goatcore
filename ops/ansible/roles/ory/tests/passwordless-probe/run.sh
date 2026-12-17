#!/usr/bin/env bash
# Passkeys as the first factor (ADR 1319 decision 11), probed on a Kratos image.
#
#   ops/ansible/roles/ory/tests/passwordless-probe/run.sh [<seconds to wait for a state change>]
#
# Starts the role's pinned Kratos image (ory_kratos_image in the role defaults,
# or KRATOS_IMAGE) on a throwaway Postgres, with passkeys as the first factor
# and passwords off, once with the identity schema's recovery address and once
# without it, runs probe.py beside each, then the role's own check
# files/ory-passkey-gaps.sh against the probe's database. Needs docker and the postgres:16-alpine and
# python:3.12-slim images. Touches nothing outside its own network and containers.
# The database password is 14 bytes or more: the goat FIPS image refuses less.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${KRATOS_IMAGE:-$(sed -n 's/^ory_kratos_image: *"\(.*\)"$/\1/p' "$HERE/../../defaults/main.yml")}"
WAIT="${1:-330}"
echo "image: $IMAGE"
tag=""
cleanup() {
  [ -n "$tag" ] || return 0
  docker rm -f "$tag" "$tag-pg" >/dev/null 2>&1 || true
  docker network rm "$tag" >/dev/null 2>&1 || true
}
trap cleanup EXIT
for variant in recovery-address no-recovery-address; do
  tag="ory-passwordless-probe-$variant-$$"
  docker network create "$tag" >/dev/null
  docker run -d --name "$tag-pg" --network "$tag" -e POSTGRES_PASSWORD=probe-password-0123 -e POSTGRES_DB=kratos postgres:16-alpine >/dev/null
  until docker exec "$tag-pg" pg_isready -U postgres -d kratos >/dev/null 2>&1; do sleep 1; done
  dsn="postgres://postgres:probe-password-0123@$tag-pg:5432/kratos?sslmode=disable"
  mounts=(-v "$HERE/kratos.yaml:/etc/config/kratos.yaml:ro" -v "$HERE/schema-$variant.json:/etc/config/schema.json:ro")
  docker run --rm --network "$tag" "${mounts[@]}" -e "DSN=$dsn" --entrypoint kratos "$IMAGE" \
    migrate sql -e --yes -c /etc/config/kratos.yaml >/dev/null
  # A database with no identity yet: nobody holds a passwordless passkey, so the check refuses (exit 3).
  rc=0; bash "$HERE/../../files/ory-passkey-gaps.sh" "$tag-pg" || rc=$?
  echo "ory-passkey-gaps.sh exit on a database with no identity: $rc (3 = no active identity holds a passwordless passkey)"
  docker run -d --name "$tag" --network "$tag" "${mounts[@]}" -e "DSN=$dsn" --entrypoint kratos "$IMAGE" \
    serve -c /etc/config/kratos.yaml >/dev/null
  echo "== schema with $variant"
  docker run --rm --network "container:$tag" -v "$HERE:/probe:ro" python:3.12-slim \
    python3 -I /probe/probe.py "$([ "$variant" = no-recovery-address ] && echo "$WAIT" || echo 0)" || true
  # The role's check before passwords go off, against this database: both probe identities lack a passkey.
  rc=0; bash "$HERE/../../files/ory-passkey-gaps.sh" "$tag-pg" || rc=$?
  echo "ory-passkey-gaps.sh exit: $rc (1 = identities without a passwordless passkey listed above)"
  # The same read with a passwordless WebAuthn credential added to one of them by SQL, in the
  # shape Kratos stores (config.credentials[].is_passwordless): that identity drops off the list.
  docker exec -u postgres "$tag-pg" psql -U postgres -d kratos -X -v ON_ERROR_STOP=1 -tAq -c "
    INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, nid, created_at, updated_at, version)
    SELECT gen_random_uuid(), '{\"credentials\":[{\"id\":\"cHJvYmU=\",\"is_passwordless\":true}]}',
           t.id, i.id, i.nid, now(), now(), 1
    FROM identities i, identity_credential_types t
    WHERE i.traits ->> 'email' = 'bare@example.org' AND t.name = 'webauthn'" >/dev/null
  rc=0; bash "$HERE/../../files/ory-passkey-gaps.sh" "$tag-pg" || rc=$?
  echo "ory-passkey-gaps.sh exit after a passwordless credential for bare@example.org: $rc"
  cleanup
done
