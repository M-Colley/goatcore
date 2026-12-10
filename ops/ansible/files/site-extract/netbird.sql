-- goatbuilder extract: from NetBird, the site's mesh peers, each person's
-- NetBird role, and the service users by reference
-- (docs/design/phoenix-site-extract.md §2.1, §2.2, §2.3). Never a setup key
-- or a personal access token.
-- A site's peers are those whose goat_peer_provenance row names the site's
-- Spock node (docs/design/phoenix-provenance.md §3). "unplaced" lists every
-- live peer with no such row, which goatbuilder refuses (GB-651). With no
-- Spock node here the goatnet has one site and "peers" is every peer.
-- psql variables: ids, a JSON array of the site's people's identity ids;
-- site, the extracted site's Spock node name. "nodes" lists the Spock nodes
-- known here, so goatbuilder refuses a site whose node is not one of them
-- rather than find no peers. A peer whose row names a node no longer in
-- spock.node (a removed site) is unplaced too.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT to_regclass('spock.local_node') IS NOT NULL AS se_spock,
       to_regclass('public.goat_peer_provenance') IS NOT NULL AS se_prov,
       to_regclass('public.peer_connections') IS NOT NULL AS se_pc \gset
SELECT '[]' AS se_nodes \gset
\if :se_spock
SELECT EXISTS (SELECT 1 FROM spock.local_node) AS se_spock,
       coalesce((SELECT jsonb_agg(n.node_name::text ORDER BY n.node_name) FROM spock.node n), '[]'::jsonb) AS se_nodes \gset
\endif
\if :se_pc
SELECT 'null' AS se_seen \gset
\else
SELECT 'to_char(p.peer_status_last_seen AT TIME ZONE ''UTC'', ''YYYY-MM-DD"T"HH24:MI:SS"Z"'')' AS se_seen \gset
\endif
\if :se_spock
\if :se_prov
WITH se_peer AS (
  SELECT p.id,
         jsonb_build_object(
           'id', p.id,
           'name', p.name,
           'user_id', p.user_id,
           'key', p.key,
           'created_at', to_char(p.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
           'last_login', to_char(p.last_login AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
           'last_seen', :se_seen,
           'groups', coalesce((SELECT jsonb_agg(g.name ORDER BY g.name)
                                 FROM public.group_peers gp JOIN public.groups g ON g.id = gp.group_id
                                WHERE gp.peer_id = p.id AND g.name <> 'All'), '[]'::jsonb)) AS j
    FROM public.peers p)
SELECT coalesce((SELECT jsonb_agg(v.j ORDER BY v.id) FROM se_peer v JOIN public.goat_peer_provenance pp ON pp.peer_id = v.id
                  WHERE pp.created_site = :'site'), '[]'::jsonb) AS se_peers,
       coalesce((SELECT jsonb_agg(jsonb_build_object('id', p.id, 'name', p.name) ORDER BY p.id) FROM public.peers p
                  WHERE NOT EXISTS (SELECT 1 FROM public.goat_peer_provenance pp
                                     WHERE pp.peer_id = p.id
                                       AND pp.created_site IN (SELECT n.node_name::text FROM spock.node n))), '[]'::jsonb) AS se_unplaced \gset
\else
SELECT '[]' AS se_peers,
       coalesce((SELECT jsonb_agg(jsonb_build_object('id', p.id, 'name', p.name) ORDER BY p.id) FROM public.peers p), '[]'::jsonb) AS se_unplaced \gset
\endif
\else
WITH se_peer AS (
  SELECT p.id,
         jsonb_build_object(
           'id', p.id,
           'name', p.name,
           'user_id', p.user_id,
           'key', p.key,
           'created_at', to_char(p.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
           'last_login', to_char(p.last_login AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
           'last_seen', :se_seen,
           'groups', coalesce((SELECT jsonb_agg(g.name ORDER BY g.name)
                                 FROM public.group_peers gp JOIN public.groups g ON g.id = gp.group_id
                                WHERE gp.peer_id = p.id AND g.name <> 'All'), '[]'::jsonb)) AS j
    FROM public.peers p)
SELECT coalesce((SELECT jsonb_agg(v.j ORDER BY v.id) FROM se_peer v), '[]'::jsonb) AS se_peers, '[]' AS se_unplaced \gset
\endif
SELECT jsonb_build_object(
         'mesh', CASE WHEN :'se_spock'::boolean THEN 'spock' ELSE 'one-site' END,
         'provenance', :'se_prov'::boolean,
         'nodes', :'se_nodes'::jsonb,
         'liveness', CASE WHEN :'se_pc'::boolean THEN 'peer_connections' ELSE 'peers' END,
         'peers', :'se_peers'::jsonb,
         'unplaced', :'se_unplaced'::jsonb,
         'roles', coalesce((SELECT jsonb_agg(jsonb_build_object('id', u.id, 'role', u.role) ORDER BY u.id)
                              FROM public.users u
                             WHERE NOT coalesce(u.is_service_user, false)
                               AND u.id IN (SELECT jsonb_array_elements_text(:'ids'::jsonb))), '[]'::jsonb),
         'service_users', coalesce((SELECT jsonb_agg(jsonb_build_object('id', u.id, 'service_user_name', u.service_user_name) ORDER BY u.id)
                                      FROM public.users u
                                     WHERE coalesce(u.is_service_user, false)), '[]'::jsonb));
COMMIT;
