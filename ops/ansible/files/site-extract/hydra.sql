-- goatbuilder extract: a site's own OAuth clients by reference, those whose id
-- ends in -<site_id> (docs/design/phoenix-site-extract.md §2.3). Never
-- client_secret; never hydra_jwk.
-- psql variables: suffix, "-<site_id>"; exclude, a JSON array of the endings
-- "-<other site_id>" of the goatnet's longer site ids that end in suffix (a
-- client of site field-lab ends in -lab too, and is not lab's).
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT coalesce(jsonb_agg(jsonb_build_object('id', c.id, 'scope', c.scope, 'redirect_uris', c.redirect_uris) ORDER BY c.id), '[]'::jsonb)
  FROM public.hydra_client c
 WHERE right(c.id, length(:'suffix')) = :'suffix'
   AND NOT EXISTS (SELECT 1 FROM json_array_elements_text(:'exclude'::json) AS x(ending)
                    WHERE right(c.id, length(x.ending)) = x.ending);
COMMIT;
