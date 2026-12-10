-- Schema version 16: carriage rules and the opt-outs from an org rule are
-- written as island mode classes them (design docs/design/island-mode-multi-writer.md
-- §5.3; inventory rows P50 to P57; gate row I2), and both tables replicate.
--
--   carriage_rules: a new rule keeps its random cr_ id (class 1). owner_site
--     is the site that made the rule, set when a row is inserted here; a row
--     this version finds, with owner_site empty, belongs to the hub the
--     installer records while every site names that hub. An accept or an
--     extend is written only at the owner (class 2, GP001 elsewhere). A revoke
--     is a goat_revocations row of kind portal.carriage_rule, at any site, and
--     carriage_rules_effective reads it, as grants_effective reads a grant's
--     (class 3). A rule past its end date reads as archived, as expired, at
--     every site; its row is archived only at the owner, with archived_at and
--     updated_at = its end date, so an extend the owner made before that date
--     is not undone by another site's archive of an older copy. The archive of
--     a revoked rule writes the time and actor of its first revocation, at any
--     site, so two sites that archive it write the same row (class 5).
--     One live org rule per org is kept per site, and value_collisions lists
--     an org with more than one for the operator to archive all but one
--     (class 4, as probation's holds at version 9). A rule is never deleted.
--   carriage_opt_outs: the owner is the site that owns the source slot
--     (portal_slot_owner_site, version 12). Opting back in sets opted_in_at
--     instead of deleting the row, so an opt-out and an opt-in made at two
--     sites resolve on one row (class 2).
--
-- The triggers are ordinary: they fire on this site's own writes and not
-- inside Spock's apply (session_replication_role = replica), so the owner's
-- changes reach every site unchanged. A portal with no site name refuses none
-- of these. Every site reaches this version before the registry joins a
-- replication set (spock_mesh_schema_floor): a row that carries owner_site
-- cannot be applied at a site whose table lacks it.

ALTER TABLE carriage_rules    ADD COLUMN owner_site  TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE carriage_opt_outs ADD COLUMN opted_in_at BIGINT;
ALTER TABLE carriage_opt_outs ADD COLUMN opted_in_by TEXT COLLATE "C";

ALTER TABLE goat_revocations DROP CONSTRAINT goat_revocations_kind_check;
ALTER TABLE goat_revocations ADD CONSTRAINT goat_revocations_kind_check CHECK (kind IN (
    'portal.api_key',        -- a vendor_api_keys row retired (rotation, rekey, collect)
    'portal.grant',          -- a grants row revoked
    'portal.network_admin',  -- a machine_grants custodian's network-admin entitlement removed
    'portal.carriage_rule')); -- a carriage_rules row revoked

DROP INDEX carriage_rules_one_org_rule;
CREATE UNIQUE INDEX carriage_rules_one_org_rule_per_site ON carriage_rules(source_org, owner_site)
  WHERE kind = 'org' AND state <> 'archived';

-- A rule's first revocation in the ledger, or nothing while it is not revoked.
CREATE FUNCTION portal_carriage_rule_revocation(p_id text, OUT at bigint, OUT actor text)
LANGUAGE sql STABLE AS $$
  SELECT floor(extract(epoch FROM r.at))::bigint, r.actor
    FROM goat_revocations r
   WHERE goat_revoked('portal.carriage_rule', p_id)
     AND r.kind = 'portal.carriage_rule' AND r.subject_id = p_id AND r.action = 'revoke'
   ORDER BY r.at, r.id
   LIMIT 1
$$;

-- Each rule as the portal reads it: a rule revoked in the ledger is archived
-- as revoked, and a rule past its end date archived as expired, whatever its
-- row says.
CREATE VIEW carriage_rules_effective AS
SELECT c.id, c.kind, c.source_slot, c.source_org, c.pod_slot, c.pod_org, c.until, c.reason,
       c.granted_by, c.accepted_by,
       CASE WHEN c.state = 'archived' THEN c.state
            WHEN v.at IS NOT NULL OR c.until <= floor(extract(epoch FROM now())) THEN 'archived'
            ELSE c.state END AS state,
       CASE WHEN c.state = 'archived' THEN c.archived_at
            WHEN v.at IS NOT NULL THEN v.at
            WHEN c.until <= floor(extract(epoch FROM now())) THEN c.until END AS archived_at,
       CASE WHEN c.state = 'archived' THEN c.archive_reason
            WHEN v.at IS NOT NULL THEN 'revoked'
            WHEN c.until <= floor(extract(epoch FROM now())) THEN 'expired' END AS archive_reason,
       CASE WHEN c.state = 'archived' THEN c.archived_by
            WHEN v.at IS NOT NULL THEN v.actor
            WHEN c.until <= floor(extract(epoch FROM now())) THEN 'expiry' END AS archived_by,
       c.reactivated_from, c.origin, c.created_at, c.updated_at, c.owner_site
  FROM carriage_rules c
  LEFT JOIN LATERAL portal_carriage_rule_revocation(c.id) v ON true;

-- Archive every rule revoked in the ledger, with values every site computes
-- alike, and every rule this site owns whose end date is at or before p_now.
-- Returns how many rules it archived.
CREATE FUNCTION portal_archive_carriage_rules(p_now bigint) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer; m integer;
BEGIN
  UPDATE carriage_rules c
     SET state = 'archived', archived_at = r.at, archive_reason = 'revoked', archived_by = r.actor, updated_at = r.at
    FROM (SELECT x.id, v.at, v.actor
            FROM carriage_rules x CROSS JOIN LATERAL portal_carriage_rule_revocation(x.id) v
           WHERE x.state <> 'archived' AND v.at IS NOT NULL) r
   WHERE c.id = r.id;
  GET DIAGNOSTICS n = ROW_COUNT;
  UPDATE carriage_rules
     SET state = 'archived', archived_at = until, archive_reason = 'expired', archived_by = 'expiry', updated_at = until
   WHERE state <> 'archived' AND until IS NOT NULL AND until <= p_now
     AND (portal_site() = '' OR portal_carriage_rule_owner(owner_site) = portal_site());
  GET DIAGNOSTICS m = ROW_COUNT;
  RETURN n + m;
END $$;

-- The site that owns a rule: the site it names, else the hub the installer
-- records while every site names that hub; NULL when none can be named.
CREATE FUNCTION portal_carriage_rule_owner(p_owner text) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce(nullif(p_owner, ''),
                  CASE WHEN portal_hub_site() IS NOT DISTINCT FROM portal_hub() THEN portal_hub_site() END)
$$;

-- Whether an UPDATE is the archive any site makes (class 5): the rule goes
-- from live to archived, as revoked at its first revocation in the ledger, and
-- nothing else changes. The archive of an expired rule is the owner's.
CREATE FUNCTION portal_carriage_rule_archive_any_site(o carriage_rules, n carriage_rules) RETURNS boolean
LANGUAGE plpgsql STABLE AS $$
DECLARE v record;
BEGIN
  IF o.state = 'archived' OR n.state <> 'archived'
     OR (to_jsonb(n) - ARRAY['state', 'archived_at', 'archive_reason', 'archived_by', 'updated_at'])
        IS DISTINCT FROM (to_jsonb(o) - ARRAY['state', 'archived_at', 'archive_reason', 'archived_by', 'updated_at']) THEN
    RETURN false;
  END IF;
  IF n.archive_reason = 'revoked' THEN
    SELECT * INTO v FROM portal_carriage_rule_revocation(o.id);
    RETURN v.at IS NOT NULL AND n.archived_at = v.at AND n.updated_at = v.at AND n.archived_by IS NOT DISTINCT FROM v.actor;
  END IF;
  RETURN false;
END $$;

CREATE FUNCTION portal_carriage_rule_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_site  text := portal_site();
  v_owner text;
BEGIN
  IF v_site = '' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.owner_site = '' THEN
      NEW.owner_site := v_site;
    ELSIF NEW.owner_site <> v_site THEN
      RAISE EXCEPTION USING ERRCODE = 'GP001',
        MESSAGE = format('carriage rule %s is made with this site as its owner, not site %s; this is site %s',
                         NEW.id, NEW.owner_site, v_site);
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('carriage rule %s is never deleted: revoke it, and it is archived', OLD.id);
  END IF;
  IF NEW.owner_site IS DISTINCT FROM OLD.owner_site THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('carriage rule %s keeps its owner site (%s); this is site %s',
                       OLD.id, coalesce(nullif(OLD.owner_site, ''), 'the hub'), v_site);
  END IF;
  IF portal_carriage_rule_archive_any_site(OLD, NEW) THEN
    RETURN NEW;
  END IF;
  v_owner := portal_carriage_rule_owner(OLD.owner_site);
  IF v_owner IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('carriage rule %s belongs to the hub, and the sites do not name one hub (portal_hub_views and the installer''s record); this is site %s',
                       OLD.id, v_site),
      HINT    = 'set one goatnet_hub_site at every site; until the sites agree no site changes it';
  END IF;
  IF v_owner IS DISTINCT FROM v_site THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('carriage rule %s is accepted and extended only at site %s, which made it, and this is site %s',
                       OLD.id, v_owner, v_site),
      HINT    = format('make this change at site %s; while that site is cut off, it waits until the link returns; a revoke is made at any site', v_owner);
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER carriage_rules_owner_refuse BEFORE INSERT OR UPDATE OR DELETE ON carriage_rules
  FOR EACH ROW EXECUTE FUNCTION portal_carriage_rule_refuse();

CREATE FUNCTION portal_carriage_opt_out_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_slot text := coalesce(NEW.source_slot, OLD.source_slot);
BEGIN
  IF portal_site() = '' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('the opt-out of %s is never deleted: opting back in sets opted_in_at', v_slot);
  END IF;
  PERFORM portal_require_slot_owner_site((SELECT idx FROM slots WHERE slot_id = v_slot), v_slot,
                                         'the opt-out from the org rule');
  RETURN NEW;
END $$;

CREATE TRIGGER carriage_opt_outs_owner_refuse BEFORE INSERT OR UPDATE OR DELETE ON carriage_opt_outs
  FOR EACH ROW EXECUTE FUNCTION portal_carriage_opt_out_refuse();

-- value_collisions (version 16) also lists an org with more than one live
-- org rule.
CREATE OR REPLACE FUNCTION portal_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
DECLARE
  -- The registry's schema is the one this function is in: with its
  -- search_path fixed, current_schema() here is pg_catalog.
  reg_schema text := (SELECT n.nspname FROM pg_catalog.pg_proc p
                        JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE p.oid = 'portal_value_collisions()'::regprocedure);
BEGIN
  RETURN QUERY
  SELECT 'invariant'::text, 'vendor_api_keys'::text, v.prefix::text,
         format('%s live API keys', count(*)), ''::text, NULL::timestamptz
    FROM vendors v JOIN vendor_api_keys k ON k.vendor_id = v.id
   WHERE portal_api_key_live(k.id)
   GROUP BY v.prefix HAVING count(*) > 1;
  -- An org whose govern admins are all removed: removal is made only at the
  -- hub from version 8, so this is left only by rows from before it or a
  -- restore.
  RETURN QUERY
  SELECT 'invariant'::text, 'govern_admins'::text, g.org::text,
         'no active govern admin'::text, ''::text, NULL::timestamptz
    FROM govern_admins g
   GROUP BY g.org HAVING count(*) FILTER (WHERE g.status = 'active') = 0;
  -- An entity held at more than one site: every hold stays in force; the
  -- operator closes all but one, each with a record.
  RETURN QUERY
  SELECT 'invariant'::text, 'probation'::text, p.ref::text,
         format('%s open holds (%s); close all but one with a record', count(*),
                string_agg(nullif(p.held_site, ''), ', ' ORDER BY p.held_site)),
         ''::text, NULL::timestamptz
    FROM probation p WHERE p.disposition = 'probation'
   GROUP BY p.ref HAVING count(*) > 1;
  -- An alias held by more than one live slot: each site, cut off, saw no
  -- live slot for it and claimed one (ADR 1039: one alias, one live slot).
  RETURN QUERY
  SELECT 'invariant'::text, 'slots'::text, s.assigned_to::text,
         format('%s live slots', count(*)), ''::text, NULL::timestamptz
    FROM slots s
   WHERE s.assigned_to IS NOT NULL AND s.revoked_at IS NULL
   GROUP BY s.assigned_to HAVING count(*) > 1;
  -- A custodian whose machines exceed the grant's quota: each site's quota
  -- check passed on its own rows. Counted as MachineQuotaFor counts them:
  -- live enrolled machines, and quarantined slots (a leaf issued for the
  -- custodian, unexpired, on a slot no longer assigned). Nothing is undone.
  RETURN QUERY
  SELECT 'invariant'::text, 'machine_grants'::text, g.custodian::text,
         format('%s machines on a quota of %s', u.n, g.quota), ''::text, NULL::timestamptz
    FROM machine_grants g
    CROSS JOIN LATERAL (
      SELECT (SELECT count(*) FROM slots s WHERE s.enrolled_by = g.custodian AND s.revoked_at IS NULL)
           + (SELECT count(DISTINCT l.slot_id) FROM slot_leaves l JOIN slots s ON s.slot_id = l.slot_id
               WHERE l.issued_for_custodian = g.custodian
                 AND l.not_after > extract(epoch FROM now())::bigint AND s.assigned_to IS NULL) AS n) u
   WHERE u.n > g.quota;
  -- An org with a live org rule made at more than one site: every rule stays
  -- in force; the operator revokes all but one.
  RETURN QUERY
  SELECT 'invariant'::text, 'carriage_rules'::text, c.source_org::text,
         format('%s live org rules (%s); revoke all but one', count(*),
                string_agg(c.id || coalesce(' at ' || nullif(c.owner_site, ''), ''), ', ' ORDER BY c.owner_site, c.id)),
         ''::text, NULL::timestamptz
    FROM carriage_rules_effective c WHERE c.kind = 'org' AND c.state <> 'archived'
   GROUP BY c.source_org HAVING count(*) > 1;
  IF to_regclass('spock.exception_log') IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH e AS (
      SELECT x.table_name::text AS tbl, x.remote_new_tup AS tup, x.remote_origin::text AS origin,
             x.retry_errored_at AS at, x.error_message AS msg,
             substring(x.error_message FROM 'unique constraint "([^"]+)"') AS con
        FROM spock.exception_log x
       WHERE x.table_schema = $1 AND x.error_message LIKE '%23505%')
    SELECT 'collision'::text, e.tbl, (
             SELECT string_agg(t->>'value', ',' ORDER BY k.ord)
               FROM pg_class ic JOIN pg_index i ON i.indexrelid = ic.oid
               CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
               JOIN LATERAL jsonb_array_elements(e.tup) t ON t->>'attname' = a.attname
              WHERE ic.relname = e.con
                AND ic.relnamespace = (SELECT n.oid FROM pg_namespace n WHERE n.nspname = $1)),
           e.con, e.origin, e.at
      FROM e
  $q$ USING reg_schema;
END $$;

-- Each function this version makes runs with a search_path of pg_catalog, the
-- registry's own schema and then pg_temp.
DO $$
DECLARE f regprocedure;
BEGIN
  FOREACH f IN ARRAY ARRAY[
      'portal_carriage_rule_revocation(text)', 'portal_archive_carriage_rules(bigint)',
      'portal_carriage_rule_owner(text)', 'portal_carriage_rule_archive_any_site(carriage_rules, carriage_rules)',
      'portal_carriage_rule_refuse()', 'portal_carriage_opt_out_refuse()', 'portal_value_collisions()']::regprocedure[]
  LOOP
    EXECUTE pg_catalog.format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
