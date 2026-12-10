-- Schema version 17: an org's display name, sponsorship and labels, a topic
-- budget, and a probation hold's decision are changed only at the site that
-- owns the record (design docs/design/island-mode-multi-writer.md §3.1 class
-- 2; gate row I6, inventory rows P3, P4, P5, P17, P32).
--
-- vendors, topic_budgets and probation get owner_site, set when a row is
-- inserted here to this site (portal_site()). A row this version finds, with
-- owner_site empty, belongs to the hub the installer records while every site
-- names that hub, as a slot in no single range does (version 12); a hold of
-- that age that records the site that made it (held_site, version 9) belongs
-- to that site. No row is
-- rewritten: the column is added with a constant default.
--
-- At a portal with a site name, a site that does not own the row is refused
-- (GP001, naming the owner; the portal answers 409 not_owner_site):
--   vendors:        an UPDATE that changes display_name, the sponsorship
--                   columns or the label columns. The columns other paths
--                   write (approval, bundle, download count, the emptied key
--                   columns) are not this rule's; nor is an org's removal
--                   (offboarding, inventory row P8, class 3, any site); nor,
--                   at the hub, the start fill of version 7
--                   (portal_start_fill_labels): an empty fidelity label of a
--                   synthetic org set to notional, nothing else changed, which
--                   only the hub runs, for every site's org;
--   topic_budgets:  any UPDATE or DELETE, except the end of an anchor's
--                   allowances (portal_end_budget), which takes authority away
--                   and runs at whichever site ends the anchor;
--   probation:      any UPDATE or DELETE.
-- At every site with a name, owner_site does not change on UPDATE (ownership
-- moves only by a takeover, not built), and an INSERT that names another site
-- as the owner is refused away from the hub (the hub re-inserts an org it keeps
-- after a prefix collision, portal_resave_vendor).
--
-- The triggers are ordinary: they fire on this site's own writes and not
-- inside Spock's apply (session_replication_role = replica), so the owner's
-- changes reach every site unchanged. Every site reaches this version before
-- the registry joins a replication set (spock_mesh_schema_floor): a row that
-- carries owner_site cannot be applied at a site whose table lacks it.

ALTER TABLE vendors       ADD COLUMN owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE topic_budgets ADD COLUMN owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE probation     ADD COLUMN owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';

-- The site that owns a row: the owner it names; for a probation hold with
-- none, the site that held it; otherwise the hub the installer records while
-- every site names that hub; NULL when none can be named.
CREATE FUNCTION portal_record_owner(p_table text, p_owner text, p_held_site text) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce(nullif(p_owner, ''),
                  CASE WHEN p_table = 'probation' THEN nullif(p_held_site, '') END,
                  CASE WHEN portal_hub_site() IS NOT DISTINCT FROM portal_hub() THEN portal_hub_site() END)
$$;

-- Refuse (GP001) unless this site owns the row, naming the owner.
CREATE FUNCTION portal_require_record_owner(p_owner text, p_what text) RETURNS void
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF p_owner IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('%s belongs to the hub, and the sites do not name one hub (portal_hub_views and the installer''s record); this is site %s',
                       p_what, portal_site()),
      HINT    = 'set one goatnet_hub_site at every site; until the sites agree no site changes it';
  END IF;
  IF p_owner IS DISTINCT FROM portal_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('%s belongs to site %s, and this is site %s', p_what, p_owner, portal_site()),
      HINT    = format('make this change at site %s; while that site is cut off, it waits until the link returns', p_owner);
  END IF;
END $$;

CREATE FUNCTION portal_owned_record_what(p_table text, p_row jsonb) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE p_table
           WHEN 'vendors'       THEN format('org %s', p_row->>'prefix')
           WHEN 'topic_budgets' THEN format('the topic budget of %s', p_row->>'owner')
           WHEN 'probation'     THEN format('probation hold %s', p_row->>'id')
         END
$$;

-- The end of an anchor's topic budget (a slot revoke, hand-over or reissue,
-- GHSA-fghv), at any site: it only takes authority away. p_before limits it to
-- a budget last set before that time. Returns the rows removed.
CREATE FUNCTION portal_end_budget(p_anchor text, p_before bigint DEFAULT NULL) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  PERFORM portal_enrolment_write_begin();
  DELETE FROM topic_budgets WHERE owner = p_anchor AND (p_before IS NULL OR updated_at < p_before);
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM portal_enrolment_write_end();
  RETURN n;
END $$;

CREATE FUNCTION portal_owned_record_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_site text := portal_site();
  v_old  jsonb;
  v_new  jsonb;
BEGIN
  IF v_site = '' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.owner_site = '' THEN
      NEW.owner_site := v_site;
    ELSIF NEW.owner_site <> v_site AND NOT portal_at_hub() THEN
      RAISE EXCEPTION USING ERRCODE = 'GP001',
        MESSAGE = format('%s is made with this site as its owner, not site %s; this is site %s',
                         portal_owned_record_what(TG_TABLE_NAME, to_jsonb(NEW)), NEW.owner_site, v_site);
    END IF;
    RETURN NEW;
  END IF;
  v_old := to_jsonb(OLD);
  IF TG_OP = 'UPDATE' THEN
    v_new := to_jsonb(NEW);
    IF NEW.owner_site IS DISTINCT FROM OLD.owner_site THEN
      RAISE EXCEPTION USING ERRCODE = 'GP001',
        MESSAGE = format('%s keeps its owner site (%s); this is site %s',
                         portal_owned_record_what(TG_TABLE_NAME, v_old), coalesce(nullif(OLD.owner_site, ''), 'the hub'), v_site);
    END IF;
    IF TG_TABLE_NAME = 'vendors'
       AND (v_old->'display_name', v_old->'sponsor_authorized', v_old->'sponsor_max_tier', v_old->'sponsor_email',
            v_old->'label_fidelity', v_old->'label_context', v_old->'label_access', v_old->'label_justification')
           IS NOT DISTINCT FROM
           (v_new->'display_name', v_new->'sponsor_authorized', v_new->'sponsor_max_tier', v_new->'sponsor_email',
            v_new->'label_fidelity', v_new->'label_context', v_new->'label_access', v_new->'label_justification') THEN
      RETURN NEW;  -- no owner edit of the org
    END IF;
    IF TG_TABLE_NAME = 'vendors' AND portal_at_hub()
       AND v_old->>'synthetic' = '1' AND v_old->>'label_fidelity' = '' AND v_new->>'label_fidelity' = 'notional'
       AND (v_new - 'label_fidelity') = (v_old - 'label_fidelity') THEN
      RETURN NEW;  -- the hub's start fill (portal_start_fill_labels, version 7)
    END IF;
  END IF;
  IF TG_OP = 'DELETE' AND TG_TABLE_NAME = 'topic_budgets' AND portal_enrolment_marked() THEN
    RETURN OLD;  -- the end of an anchor's budget (portal_end_budget)
  END IF;
  PERFORM portal_require_record_owner(portal_record_owner(TG_TABLE_NAME, OLD.owner_site, v_old->>'held_site'),
                               portal_owned_record_what(TG_TABLE_NAME, v_old));
  RETURN coalesce(NEW, OLD);
END $$;

CREATE TRIGGER vendors_owner_refuse BEFORE INSERT OR UPDATE ON vendors
  FOR EACH ROW EXECUTE FUNCTION portal_owned_record_refuse();
CREATE TRIGGER topic_budgets_owner_refuse BEFORE INSERT OR UPDATE OR DELETE ON topic_budgets
  FOR EACH ROW EXECUTE FUNCTION portal_owned_record_refuse();
CREATE TRIGGER probation_owner_refuse BEFORE INSERT OR UPDATE OR DELETE ON probation
  FOR EACH ROW EXECUTE FUNCTION portal_owned_record_refuse();

-- Each function above resolves every name through pg_catalog, the registry's
-- schema and then pg_temp, whatever search_path the caller has.
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['portal_record_owner(text,text,text)', 'portal_require_record_owner(text,text)',
                           'portal_owned_record_what(text,jsonb)',
                           'portal_end_budget(text,bigint)', 'portal_owned_record_refuse()'] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
