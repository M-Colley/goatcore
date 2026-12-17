#!/usr/bin/env bash
# ory-passkey-gaps.sh [<postgres container>]: who could not sign in without a password?
#
# Lists every active Kratos identity that holds no passwordless WebAuthn
# credential, one Kratos identity id per line (no email: the list lands in play
# output and logs). It reads named columns of the
# kratos database in the site's Ory Postgres (default container postgres-a):
# identities.id and state, and for each identity_credentials
# row of the `webauthn` type the JSON path config -> 'credentials' -> n ->>
# 'is_passwordless'. The ory role runs it at each site against that site's own
# database; the hub's holds every site's identities by replication. A WebAuthn credential registered while WebAuthn was a second
# factor has is_passwordless false and does not count.
#
# The ory role runs it before it lets a goatnet turn passwords off
# (ory_kratos_password_enabled: false, ADR 1319 decision 11).
#
#   exit 0  none, and at least one active identity holds a passwordless passkey
#   exit 1  one or more, listed on stdout
#   exit 2  the database could not be read, or its count was not a number; nothing
#           was checked (stderr says why)
#   exit 3  none lacks one because no active identity holds one (a site with no
#           active identity at all): with passwords off nobody could sign in, and
#           only the id console mints the recovery code that would let someone in
set -euo pipefail
pg="${1:-postgres-a}"
sql="
SELECT i.id::text
FROM public.identities i
WHERE i.state = 'active'
  AND NOT EXISTS (
    SELECT 1
    FROM public.identity_credentials c
    JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
    CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.config::jsonb -> 'credentials', '[]'::jsonb)) AS cred
    WHERE c.identity_id = i.id
      AND t.name = 'webauthn'
      AND coalesce((cred ->> 'is_passwordless')::boolean, false))
ORDER BY 1"
if ! out=$(docker exec -u postgres "$pg" psql -U postgres -d kratos -X -v ON_ERROR_STOP=1 -tAq \
             -c "SET search_path = pg_catalog; SET ROLE NONE;" -c "$sql" 2>&1); then
  echo "cannot read identities from the kratos database of container $pg: $(printf '%s' "$out" | tr '\n' ' ')" >&2
  exit 2
fi
if [ -n "$out" ]; then
  printf '%s\n' "$out"
  exit 1
fi
held="
SELECT count(*)
FROM public.identities i
WHERE i.state = 'active'
  AND EXISTS (
    SELECT 1
    FROM public.identity_credentials c
    JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
    CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.config::jsonb -> 'credentials', '[]'::jsonb)) AS cred
    WHERE c.identity_id = i.id
      AND t.name = 'webauthn'
      AND coalesce((cred ->> 'is_passwordless')::boolean, false))"
if ! n=$(docker exec -u postgres "$pg" psql -U postgres -d kratos -X -v ON_ERROR_STOP=1 -tAq \
           -c "SET search_path = pg_catalog; SET ROLE NONE;" -c "$held" 2>&1); then
  echo "cannot read identities from the kratos database of container $pg: $(printf '%s' "$n" | tr '\n' ' ')" >&2
  exit 2
fi
case "$n" in
  '' | *[!0-9]*)
    echo "cannot count passwordless passkeys in the kratos database of container $pg: psql printed '$n'" >&2
    exit 2
    ;;
esac
if [ "$n" -eq 0 ]; then
  echo "no active identity in the kratos database of container $pg holds a passwordless passkey" >&2
  exit 3
fi
exit 0
