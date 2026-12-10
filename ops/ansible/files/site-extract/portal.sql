-- goatbuilder extract: the machine slots a site owns, from the portal
-- registry (docs/design/phoenix-site-extract.md §2.2): a slot is owned by the
-- site whose slot range alone holds its idx, else by the hub: the rule of
-- portal_slot_owner, written out here because that function takes the caller's
-- search_path and this read runs with pg_catalog only. Each slot with its
-- current fabric leaf by reference.
-- Named columns only: never a bundle token or path.
-- psql variables: schema (the registry's schema), site and hub (Spock node names).
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT coalesce(jsonb_agg(jsonb_build_object(
         'slot_id', s.slot_id,
         'node_class', s.node_class,
         'enrolled_by', s.enrolled_by,
         'assigned_at', s.assigned_at,
         'workloads', s.workloads,
         'leaf', (SELECT jsonb_build_object('serial', l.serial, 'generation', l.generation, 'not_after', l.not_after)
                    FROM :"schema".slot_leaves l
                   WHERE l.slot_id = s.slot_id AND l.superseded_at IS NULL
                   ORDER BY l.generation DESC LIMIT 1)
       ) ORDER BY s.slot_id), '[]'::jsonb)
  FROM :"schema".slots s
 WHERE s.assigned_to IS NOT NULL
   AND coalesce(nullif((SELECT CASE WHEN count(DISTINCT r.site) = 1 THEN min(r.site) ELSE '' END
                          FROM :"schema".slot_ranges r
                         WHERE s.idx BETWEEN r.lo AND r.hi), ''), :'hub') = :'site';
COMMIT;
