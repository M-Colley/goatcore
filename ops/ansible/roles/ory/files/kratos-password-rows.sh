#!/usr/bin/env bash
# kratos-password-rows.sh [<postgres container>]: are any password hashes left?
#
# The done check of the password purge (ADR 1319 decision 11): run at the hub,
# whose kratos database holds every identity's credentials by replication,
# zero password rows means every hash in the goatnet is gone. Lists each row
# left, `<identity id> <owner site>` (the owner, from goat_identity_owner where
# installed, is the site that must run the purge). No email: the list lands in
# play output and logs.
#
#   exit 0  no password row
#   exit 1  one or more, listed on stdout
#   exit 2  the database could not be read; nothing was checked (stderr says why)
set -euo pipefail
pg="${1:-postgres-a}"
psql_() { docker exec -u postgres "$pg" psql -U postgres -d kratos -X -v ON_ERROR_STOP=1 -tAq \
             -c "SET search_path = pg_catalog; SET ROLE NONE;" -c "$1" 2>&1; }
if ! has_owner=$(psql_ "SELECT to_regprocedure('public.goat_identity_owner(jsonb)') IS NOT NULL"); then
  echo "cannot read the kratos database of container $pg: $(printf '%s' "$has_owner" | tr '\n' ' ')" >&2
  exit 2
fi
owner="'-'"
[ "$has_owner" = t ] && owner="coalesce(public.goat_identity_owner(i.metadata_admin::jsonb), '-')"
sql="
SELECT c.identity_id::text || ' ' || $owner
  FROM public.identity_credentials c
  JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
  JOIN public.identities i ON i.id = c.identity_id
 WHERE t.name = 'password'
 ORDER BY 1"
if ! out=$(psql_ "$sql"); then
  echo "cannot read password rows from the kratos database of container $pg: $(printf '%s' "$out" | tr '\n' ' ')" >&2
  exit 2
fi
if [ -n "$out" ]; then
  printf '%s\n' "$out"
  exit 1
fi
exit 0
