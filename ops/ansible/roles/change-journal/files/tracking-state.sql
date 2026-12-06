SELECT json_build_object(
  'replicated', coalesce((SELECT json_agg(DISTINCT format('%I.%I', n.nspname, c.relname))
                            FROM spock.replication_set_table rt
                            JOIN spock.replication_set rs ON rs.set_id = rt.set_id
                            JOIN spock.local_node ln ON ln.node_id = rs.set_nodeid
                            JOIN pg_class c ON c.oid = rt.set_reloid
                            JOIN pg_namespace n ON n.oid = c.relnamespace), '[]'),
  'tracked', coalesce((SELECT json_agg(cj.qname(t.relid)) FROM cj.tracked t
                        WHERE EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = t.relid)), '[]'),
  'capturing', coalesce((SELECT json_agg(cj.qname(t.relid)) FROM cj.tracked t
                          WHERE EXISTS (SELECT 1 FROM pg_trigger g
                                         WHERE g.tgrelid = t.relid AND g.tgname = 'cj_capture' AND g.tgenabled = 'A')), '[]'),
  'stale', (SELECT count(*) FROM cj.tracked t WHERE NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = t.relid)),
  'cj_owner_ok', (SELECT NOT (r.rolcanlogin OR r.rolsuper) AND NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = r.oid)
                    FROM pg_roles r WHERE r.rolname = 'cj_owner')
)
