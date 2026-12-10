#!/usr/bin/env bash
# kratos-password-purge.sh [<postgres container>]: delete the stored password
# hashes of the identities this site owns (ADR 1319 decision 11, "The stored
# hashes"). The ory role runs it at every site once ory_kratos_password_enabled
# is false and Kratos runs with the password method off.
#
# A credential changes only at its identity's owner (ADR 1205 D6:
# goat_owner_creds refuses the delete at any other site), so each site deletes
# the rows of the identities it owns, read with goat_identity_owner and
# goat_is_this_node from hub-authority/kratos.sql, and replication carries the
# deletes to every site. Where those functions are not installed or the
# database has no Spock node, there is one site and it owns every identity.
# Each row's identifiers go with it (ON DELETE CASCADE).
#
# It deletes nothing while any identity it would purge is active and holds no
# passwordless WebAuthn credential (the check of files/ory-passkey-gaps.sh, for
# exactly these identities, in the same transaction as the delete): passwords
# off would lock that person out, and the hash is their last way in.
#
# Prints `deleted <n>` and `remaining <n>` (password rows left in this
# database, owned by other sites until they run it too).
#   exit 0  ran
#   exit 1  refused: the identities without a passwordless passkey, one
#           identity id per line on stdout (no email: it lands in play
#           output and logs); nothing was deleted
#   exit 2  the database could not be written or read (stderr says why)
set -euo pipefail
pg="${1:-postgres-a}"
sql="
SET search_path = pg_catalog;
SET ROLE NONE;
DO \$\$
DECLARE
  owner_aware boolean := to_regprocedure('public.goat_identity_owner(jsonb)') IS NOT NULL
                     AND to_regprocedure('public.goat_is_this_node(text)') IS NOT NULL
                     AND to_regprocedure('public.goat_local_node()') IS NOT NULL;
  local_node text;
  gaps text;
  n bigint;
BEGIN
  IF owner_aware THEN
    EXECUTE 'SELECT public.goat_local_node()' INTO local_node;
  END IF;
  -- The password rows this site deletes: its own identities' (every one where
  -- there is no owner record or Spock node).
  CREATE TEMP TABLE purge_target ON COMMIT DROP AS
    SELECT c.id AS credential_id, c.identity_id
      FROM public.identity_credentials c
      JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
     WHERE t.name = 'password';
  IF owner_aware AND local_node IS NOT NULL THEN
    EXECUTE 'DELETE FROM purge_target p USING public.identities i
              WHERE i.id = p.identity_id
                AND NOT public.goat_is_this_node(public.goat_identity_owner(i.metadata_admin::jsonb))';
  END IF;
  SELECT string_agg(i.id::text, E'\\n' ORDER BY i.id::text)
    INTO gaps
    FROM public.identities i
   WHERE i.state = 'active'
     AND i.id IN (SELECT identity_id FROM purge_target)
     AND NOT EXISTS (
           SELECT 1
             FROM public.identity_credentials c
             JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
            CROSS JOIN LATERAL jsonb_array_elements(coalesce(c.config::jsonb -> 'credentials', '[]'::jsonb)) AS cred
            WHERE c.identity_id = i.id AND t.name = 'webauthn'
              AND coalesce((cred ->> 'is_passwordless')::boolean, false));
  IF gaps IS NOT NULL THEN
    RAISE EXCEPTION USING MESSAGE = 'passkey gaps' || E'\\n' || gaps;
  END IF;
  DELETE FROM public.identity_credentials WHERE id IN (SELECT credential_id FROM purge_target);
  GET DIAGNOSTICS n = ROW_COUNT;
  RAISE NOTICE 'deleted %', n;
END \$\$;
SELECT 'remaining ' || count(*) FROM public.identity_credentials c
  JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
 WHERE t.name = 'password';"
if ! out=$(docker exec -u postgres "$pg" psql -U postgres -d kratos -X -v ON_ERROR_STOP=1 -tAq -c "$sql" 2>&1); then
  if printf '%s\n' "$out" | grep -q 'passkey gaps'; then
    # the refusal: print the identities, one per line, without psql's prefix
    printf '%s\n' "$out" | sed -n '/passkey gaps/,$p' | sed '1d; /^CONTEXT:/,$d; s/^ERROR: *//'
    exit 1
  fi
  echo "cannot purge password rows in the kratos database of container $pg: $(printf '%s' "$out" | tr '\n' ' ')" >&2
  exit 2
fi
printf '%s\n' "$out" | sed -n 's/^NOTICE: *//p; /^remaining /p'
