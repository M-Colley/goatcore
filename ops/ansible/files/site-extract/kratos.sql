-- goatbuilder extract: the people a site owns, read at one instant from Kratos
-- (docs/design/phoenix-site-extract.md §2.1). Named columns only (§3): of
-- identity_credentials it reads updated_at of every row and config of webauthn
-- rows alone, and of those only each credential's id, public_key and
-- is_passwordless (ADR 1319 decisions 4 and 11: whether Kratos registered it as a
-- passwordless, first-factor credential).
-- psql variables: site and hub, Spock node names; an identity with no
-- owner_site belongs to the hub (ADR 1205 D5). created_site is the site that
-- created the identity (docs/design/phoenix-provenance.md §2); NULL for one
-- created before the store recorded it, and NULL at a site with no Spock node
-- (a goatnet of one site), where the store's triggers neither write nor guard it.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TimeZone = 'UTC';
SELECT to_regclass('spock.local_node') IS NOT NULL AS se_spock \gset
\if :se_spock
SELECT EXISTS (SELECT 1 FROM spock.local_node) AS se_spock \gset
\endif
-- last_active (docs/design/phoenix-provenance.md §4): the latest seen_on over
-- every site's row in goat_identity_seen, null when no site has one. A site
-- without the table (a goatnet of one site runs no ory-narrow-repset) leaves
-- the key out.
SELECT CASE WHEN to_regclass('public.goat_identity_seen') IS NULL THEN '''{}''::jsonb'
            ELSE 'jsonb_build_object(''last_active'', (SELECT to_char(max(s.seen_on), ''YYYY-MM-DD'') FROM public.goat_identity_seen s WHERE s.identity_id = p.id))'
       END AS last_active \gset
WITH people AS (
  SELECT id,
         traits->'email' AS email,
         traits->'name' AS name,
         traits->'groups' AS groups,
         metadata_public->'groups' AS public_groups,
         traits->'aff' AS aff,
         traits->'org' AS org,
         coalesce(nullif(metadata_admin->>'owner_site', ''), :'hub') AS owner_site,
         CASE WHEN :'se_spock'::boolean THEN nullif(metadata_admin->>'created_site', '') END AS created_site,
         created_at
    FROM public.identities
   WHERE coalesce(nullif(metadata_admin->>'owner_site', ''), :'hub') = :'site'
), webauthn AS MATERIALIZED (
  SELECT c.identity_id, c.config->'credentials' AS creds
    FROM public.identity_credentials c
    JOIN public.identity_credential_types t ON t.id = c.identity_credential_type_id
   WHERE t.name = 'webauthn' AND c.identity_id IN (SELECT id FROM people)
)
SELECT coalesce(jsonb_agg(jsonb_build_object(
         'id', p.id::text,
         'email', p.email,
         'name', p.name,
         'groups', p.groups,
         'public_groups', p.public_groups,
         'aff', p.aff,
         'org', p.org,
         'owner_site', p.owner_site,
         'created_site', p.created_site,
         'created_at', to_char(p.created_at, 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
         'credential_changed_at', (SELECT to_char(max(c.updated_at), 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                                     FROM public.identity_credentials c WHERE c.identity_id = p.id),
         'passkeys', coalesce((SELECT jsonb_agg(jsonb_build_object('id', e->>'id', 'public_key', e->>'public_key',
                                                     'is_passwordless', CASE jsonb_typeof(e->'is_passwordless') WHEN 'boolean' THEN e->'is_passwordless' ELSE 'false'::jsonb END) ORDER BY e->>'id')
                                 FROM webauthn w,
                                      jsonb_array_elements(CASE WHEN jsonb_typeof(w.creds) = 'array' THEN w.creds ELSE '[]'::jsonb END) e
                                WHERE w.identity_id = p.id), '[]'::jsonb)
       ) || :last_active ORDER BY p.id::text), '[]'::jsonb)
  FROM people p;
COMMIT;
