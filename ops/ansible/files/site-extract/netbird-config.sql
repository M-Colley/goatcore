-- goatbuilder extract: NetBird's replicated settings, for the drift report
-- (ADR 1319 decision 5, docs/design/phoenix-site-extract.md §4.1). Named columns
-- only, as every read of the extract (design §3): names, groups and ids, never
-- setup_keys.key. A table this NetBird does not have reads as an empty list and
-- is named under "absent"; goatbuilder refuses when a core table is absent.
-- A list column NetBird keeps as JSON text is passed as that text.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT to_regclass('public.groups') IS NOT NULL AS se_t_groups,
       to_regclass('public.policies') IS NOT NULL AS se_t_policies,
       to_regclass('public.posture_checks') IS NOT NULL AS se_t_posture,
       to_regclass('public.routes') IS NOT NULL AS se_t_routes,
       to_regclass('public.networks') IS NOT NULL AS se_t_networks,
       to_regclass('public.network_routers') IS NOT NULL AS se_t_routers,
       to_regclass('public.network_resources') IS NOT NULL AS se_t_resources,
       to_regclass('public.name_server_groups') IS NOT NULL AS se_t_ns,
       to_regclass('public.zones') IS NOT NULL AS se_t_zones,
       to_regclass('public.records') IS NOT NULL AS se_t_records,
       to_regclass('public.setup_keys') IS NOT NULL AS se_t_keys,
       to_regclass('public.accounts') IS NOT NULL AS se_t_dns \gset
SELECT '[]' AS se_groups \gset
\if :se_t_groups
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name, 'issued', t.issued) ORDER BY t.id), '[]'::jsonb) AS se_groups FROM public.groups t \gset
\endif
SELECT '[]' AS se_policies \gset
\if :se_t_policies
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name, 'enabled', t.enabled) ORDER BY t.id), '[]'::jsonb) AS se_policies FROM public.policies t \gset
\endif
SELECT '[]' AS se_posture \gset
\if :se_t_posture
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name) ORDER BY t.id), '[]'::jsonb) AS se_posture FROM public.posture_checks t \gset
\endif
SELECT '[]' AS se_routes \gset
\if :se_t_routes
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', coalesce(nullif(t.net_id, ''), t.description), 'network', t.network, 'domains', t.domains) ORDER BY t.id), '[]'::jsonb) AS se_routes FROM public.routes t \gset
\endif
SELECT '[]' AS se_networks \gset
\if :se_t_networks
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name) ORDER BY t.id), '[]'::jsonb) AS se_networks FROM public.networks t \gset
\endif
SELECT '[]' AS se_routers \gset
\if :se_t_routers
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'network_id', t.network_id, 'peer', t.peer, 'peer_groups', t.peer_groups) ORDER BY t.id), '[]'::jsonb) AS se_routers FROM public.network_routers t \gset
\endif
SELECT '[]' AS se_resources \gset
\if :se_t_resources
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'network_id', t.network_id, 'name', t.name) ORDER BY t.id), '[]'::jsonb) AS se_resources FROM public.network_resources t \gset
\endif
SELECT '[]' AS se_ns \gset
\if :se_t_ns
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name, 'domains', t.domains) ORDER BY t.id), '[]'::jsonb) AS se_ns FROM public.name_server_groups t \gset
\endif
SELECT '[]' AS se_zones \gset
\if :se_t_zones
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.domain) ORDER BY t.id), '[]'::jsonb) AS se_zones FROM public.zones t \gset
\endif
SELECT '[]' AS se_records \gset
\if :se_t_records
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name, 'type', t.type, 'zone_id', t.zone_id) ORDER BY t.id), '[]'::jsonb) AS se_records FROM public.records t \gset
\endif
SELECT '[]' AS se_keys \gset
\if :se_t_keys
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name, 'revoked', t.revoked, 'auto_groups', t.auto_groups) ORDER BY t.id), '[]'::jsonb) AS se_keys FROM public.setup_keys t \gset
\endif
SELECT '[]' AS se_dns \gset
\if :se_t_dns
SELECT coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'disabled_management_groups', t.dns_settings_disabled_management_groups) ORDER BY t.id), '[]'::jsonb) AS se_dns FROM public.accounts t \gset
\endif
SELECT jsonb_build_object('groups', :'se_groups'::jsonb,
       'policies', :'se_policies'::jsonb,
       'posture_checks', :'se_posture'::jsonb,
       'routes', :'se_routes'::jsonb,
       'networks', :'se_networks'::jsonb,
       'network_routers', :'se_routers'::jsonb,
       'network_resources', :'se_resources'::jsonb,
       'name_server_groups', :'se_ns'::jsonb,
       'zones', :'se_zones'::jsonb,
       'records', :'se_records'::jsonb,
       'setup_keys', :'se_keys'::jsonb,
       'dns_settings', :'se_dns'::jsonb,
       'absent', (SELECT coalesce(jsonb_agg(t ORDER BY t), '[]'::jsonb)
                    FROM unnest(ARRAY['groups', 'policies', 'policy_rules', 'posture_checks', 'routes', 'networks',
                                      'network_routers', 'network_resources', 'name_server_groups', 'zones',
                                      'records', 'setup_keys', 'accounts']) t
                   WHERE to_regclass('public.' || t) IS NULL));
COMMIT;
