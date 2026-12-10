-- goatbuilder extract: who sponsored each person, from the ID console's
-- onboard proposals (docs/design/phoenix-site-extract.md §2.1). A proposal
-- names its person by email; one in status onboarded, or later on the offboard
-- leg, onboarded that person. Named columns only.
-- psql variables: schema (the onboard store's schema), emails (a JSON array of
-- the site's people's emails, lowercased).
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT coalesce(jsonb_agg(jsonb_build_object('email', x.email, 'sponsor', x.sponsor) ORDER BY x.email, x.sponsor), '[]'::jsonb)
  FROM (SELECT DISTINCT lower(email) AS email, sponsor
          FROM :"schema".onboard_proposals
         WHERE (status = 'onboarded' OR status LIKE 'offboard%')
           AND lower(email) IN (SELECT jsonb_array_elements_text(:'emails'::jsonb))) x;
COMMIT;
