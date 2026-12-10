-- goatbuilder extract: from NetBird, the number of mesh peers (no record on
-- main says which site a peer belongs to, so a goatnet with any peer is
-- refused, GB-651), each person's NetBird role, and the service users by
-- reference (docs/design/phoenix-site-extract.md §2.1, §2.2, §2.3). Never a
-- setup key or a personal access token.
-- psql variable: ids, a JSON array of the site's people's identity ids.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT jsonb_build_object(
         'peers', (SELECT count(*) FROM public.peers),
         'roles', coalesce((SELECT jsonb_agg(jsonb_build_object('id', u.id, 'role', u.role) ORDER BY u.id)
                              FROM public.users u
                             WHERE NOT coalesce(u.is_service_user, false)
                               AND u.id IN (SELECT jsonb_array_elements_text(:'ids'::jsonb))), '[]'::jsonb),
         'service_users', coalesce((SELECT jsonb_agg(jsonb_build_object('id', u.id, 'service_user_name', u.service_user_name) ORDER BY u.id)
                                      FROM public.users u
                                     WHERE coalesce(u.is_service_user, false)), '[]'::jsonb));
COMMIT;
