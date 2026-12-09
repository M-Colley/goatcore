-- Hub directives, NetBird management database (ADR 1205).
--
-- The hub is the goatnet's highest-echelon site. It is the only site whose
-- changes take precedence over another site's, and the only site that can
-- sever another. It acts on other sites only through rows in
-- goat_hub_directives, which every site's spock-hub-directives timer carries
-- out locally.
--
--   1. LEDGER   - goat_hub_directives is insert-only and in the netbird_mgmt
--                 repset, so every directive reaches every site. Fresh uuid
--                 keys never conflict.
--   2. ORIGIN   - goat_hub_directive_origin(id) names the Spock node whose
--                 commit wrote the row: this node for a local commit, else the
--                 node Spock records as the commit's replication origin
--                 (its node_id, kept with the commit timestamp). The
--                 timer accepts a directive only when that node is the hub it
--                 has in its own configuration, so a row written at any other
--                 site is refused even if it claims to come from the hub.
--   3. APPLIED  - goat_hub_directive_applied records what this site did with
--                 each directive. It is in no repset: each site keeps its own.
--
-- Requires track_commit_timestamp = on, which Spock already requires.
-- Idempotent: safe to re-run.

BEGIN;

CREATE TABLE IF NOT EXISTS public.goat_hub_directives (
    id       uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind     text        NOT NULL CHECK (kind IN (
                 'sever_site',        -- subject: Spock node name to cut off
                 'restore_site',      -- subject: Spock node name, after re-seed
                 'identity_edit',     -- subject: Kratos identity id; body.patch: JSON Patch
                 'identity_delete',   -- subject: Kratos identity id
                 'identity_resave',   -- subject: Kratos identity id
                 'transfer_owner',    -- subject: Kratos identity id; body.site: new owner
                 'netbird_push',      -- subject: NetBird account id (inventory rule X15)
                 'admit_site')),      -- subject: Spock node name; body.reason, body.expires (D9)
    subject  text        NOT NULL,
    body     jsonb       NOT NULL DEFAULT '{}'::jsonb,
    at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor    text        NOT NULL DEFAULT current_user
);
CREATE INDEX IF NOT EXISTS goat_hub_directives_at ON public.goat_hub_directives (at, id);

CREATE OR REPLACE FUNCTION goat_hub_directives_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'goat_hub_directives is insert-only (ADR 1205)';
END $$;
DROP TRIGGER IF EXISTS goat_hub_directives_immutable ON public.goat_hub_directives;
CREATE TRIGGER goat_hub_directives_immutable BEFORE UPDATE OR DELETE ON public.goat_hub_directives
  FOR EACH ROW EXECUTE FUNCTION goat_hub_directives_immutable();
ALTER TABLE public.goat_hub_directives ENABLE ALWAYS TRIGGER goat_hub_directives_immutable;

CREATE TABLE IF NOT EXISTS public.goat_hub_directive_applied (
    id       uuid        PRIMARY KEY,
    verdict  text        NOT NULL CHECK (verdict IN ('applied', 'not_owner', 'refused_origin', 'refused', 'failed')),
    origin   text,
    detail   text,
    at       timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- A ledger created before a kind or verdict was added takes the current
-- lists. Every site installs this file before the hub issues a new kind: a
-- row of a kind a site's check does not list fails at that site's apply.
ALTER TABLE public.goat_hub_directives DROP CONSTRAINT IF EXISTS goat_hub_directives_kind_check;
ALTER TABLE public.goat_hub_directives ADD CONSTRAINT goat_hub_directives_kind_check CHECK (kind IN (
    'sever_site', 'restore_site', 'identity_edit', 'identity_delete', 'identity_resave', 'transfer_owner',
    'netbird_push', 'admit_site'));
ALTER TABLE public.goat_hub_directive_applied DROP CONSTRAINT IF EXISTS goat_hub_directive_applied_verdict_check;
ALTER TABLE public.goat_hub_directive_applied ADD CONSTRAINT goat_hub_directive_applied_verdict_check
    CHECK (verdict IN ('applied', 'not_owner', 'refused_origin', 'refused', 'failed'));

-- The Spock node whose commit wrote directive p_id, or NULL when it cannot
-- be told (no commit timestamp kept, or an origin that is no Spock node).
-- Spock's apply stamps each applied commit with the originating node's
-- node_id as its replication origin; a local commit has origin 0.
CREATE OR REPLACE FUNCTION goat_hub_directive_origin(p_id uuid) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT CASE
           WHEN o.roident = 0 THEN
             (SELECT n.node_name FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id)
           ELSE
             (SELECT n.node_name FROM spock.node n WHERE n.node_id = o.roident)
         END
    FROM public.goat_hub_directives d,
         LATERAL pg_xact_commit_timestamp_origin(d.xmin) o
   WHERE d.id = p_id AND o.timestamp IS NOT NULL;
$$;

-- What is wrong with an admit_site's body, or NULL when it admits now
-- (ADR 1205 D9): body.reason a non-empty string, body.expires an ISO 8601
-- time with its offset (one without would be read in the server's zone) that
-- is still ahead.
CREATE OR REPLACE FUNCTION goat_hub_admit_problem(p_body jsonb) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
  t timestamptz;
BEGIN
  IF jsonb_typeof(p_body -> 'reason') IS DISTINCT FROM 'string' OR btrim(p_body ->> 'reason') = '' THEN
    RETURN 'body.reason is missing or empty';
  END IF;
  IF jsonb_typeof(p_body -> 'expires') IS DISTINCT FROM 'string'
     OR (p_body ->> 'expires') !~ '(Z|[+-][0-9]{2}(:?[0-9]{2})?)$' THEN
    RETURN 'body.expires is not a time with its offset, e.g. 2026-12-15T00:00:00+00:00';
  END IF;
  BEGIN
    t := (p_body ->> 'expires')::timestamptz;
  EXCEPTION WHEN others THEN
    RETURN 'body.expires is not a time: ' || (p_body ->> 'expires');
  END;
  IF t <= now() THEN
    RETURN 'expired at ' || t::text;
  END IF;
  RETURN NULL;
END $$;

-- Whether this site may create a subscription from node p_node (ADR 1205
-- D9). A node the hub ever severed needs a restore_site later than its last
-- sever_site; any other node needs an admit_site that has not expired. Only
-- directives this site applied count: they passed the D2 origin check. p_node
-- is the node's netbird name; for kratos and hydra the caller strips _<db>.
CREATE OR REPLACE FUNCTION goat_hub_authorized(p_node text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  WITH d AS (
    SELECT d.kind, d.at, d.body
      FROM public.goat_hub_directives d
      JOIN public.goat_hub_directive_applied a ON a.id = d.id AND a.verdict = 'applied'
     WHERE d.subject = p_node AND d.kind IN ('admit_site', 'sever_site', 'restore_site')
  ), s AS (
    SELECT max(at) AS at FROM d WHERE kind = 'sever_site'
  )
  SELECT CASE
           WHEN s.at IS NOT NULL THEN EXISTS (SELECT 1 FROM d WHERE kind = 'restore_site' AND d.at > s.at)
           ELSE EXISTS (SELECT 1 FROM d WHERE kind = 'admit_site' AND public.goat_hub_admit_problem(d.body) IS NULL)
         END
    FROM s;
$$;

-- Directives this site has not yet acted on, oldest first.
CREATE OR REPLACE VIEW goat_hub_directives_pending AS
  SELECT d.*, goat_hub_directive_origin(d.id) AS origin
    FROM public.goat_hub_directives d
   WHERE NOT EXISTS (SELECT 1 FROM public.goat_hub_directive_applied a WHERE a.id = d.id)
   ORDER BY d.at, d.id;

COMMIT;
