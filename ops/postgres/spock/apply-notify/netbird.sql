-- apply-notify/netbird.sql: a NetBird change that Spock applies at this site
-- notifies this site's management (docs/design/island-mode-multi-writer.md
-- section 3.4).
--
-- NetBird management pushes network maps only after a write it made itself.
-- Each NetBird table of the netbird_mgmt repset gets a row trigger, enabled
-- ALWAYS so it fires inside Spock's apply, that sends
--   NOTIFY goat_netbird_applied, '<account id>'
-- for a change management did not make: one written under
-- session_replication_role = replica, which is how Spock applies a change
-- (and how goat's own repairs write). A row with no account id sends an
-- empty payload, which means every account; so does a replicated TRUNCATE.
-- Postgres sends notifications at commit and sends identical ones from one
-- transaction once. The test reads a setting any role may read, so a NetBird
-- writer without superuser writes as before.
--
-- Installed by spock-mesh-peering after NetBird has created its tables, and
-- by the partition harness; idempotent. A table of the list that does not
-- exist stops the install.

CREATE OR REPLACE FUNCTION goat_netbird_apply_notify() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  r jsonb;
BEGIN
  IF current_setting('session_replication_role') <> 'replica' THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'TRUNCATE' THEN
    PERFORM pg_notify('goat_netbird_applied', '');
    RETURN NULL;
  END IF;
  -- NetBird stamps a token's last use on every API call it authenticates
  -- (MarkPATUsed); that changes no network map, and the row has no account id,
  -- so it would push every account at every other site.
  IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'personal_access_tokens'
     AND to_jsonb(NEW) - 'last_used' = to_jsonb(OLD) - 'last_used' THEN
    RETURN NULL;
  END IF;
  IF TG_OP = 'DELETE' THEN r := to_jsonb(OLD); ELSE r := to_jsonb(NEW); END IF;
  PERFORM pg_notify('goat_netbird_applied',
                    coalesce(CASE WHEN TG_TABLE_NAME = 'accounts' THEN r->>'id' ELSE r->>'account_id' END, ''));
  RETURN NULL;
END;
$$;

DO $$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'accounts', 'account_onboardings', 'group_peers', 'groups', 'jobs',
    'name_server_groups', 'network_resources', 'network_routers', 'networks',
    'peers', 'personal_access_tokens', 'policies', 'policy_rules',
    'posture_checks', 'records', 'routes', 'setup_keys', 'user_invites',
    'users', 'zones'
  ] LOOP
    IF to_regclass(format('public.%I', t)) IS NULL THEN
      RAISE EXCEPTION 'apply-notify: NetBird table public.% does not exist; install after NetBird has created its tables', t;
    END IF;
    -- CREATE OR REPLACE takes a lighter lock than a drop and create.
    EXECUTE format('CREATE OR REPLACE TRIGGER goat_netbird_apply_notify AFTER INSERT OR UPDATE OR DELETE ON public.%I
                    FOR EACH ROW EXECUTE FUNCTION goat_netbird_apply_notify()', t);
    EXECUTE format('CREATE OR REPLACE TRIGGER goat_netbird_apply_notify_truncate AFTER TRUNCATE ON public.%I
                    FOR EACH STATEMENT EXECUTE FUNCTION goat_netbird_apply_notify()', t);
    EXECUTE format('ALTER TABLE public.%I ENABLE ALWAYS TRIGGER goat_netbird_apply_notify', t);
    EXECUTE format('ALTER TABLE public.%I ENABLE ALWAYS TRIGGER goat_netbird_apply_notify_truncate', t);
  END LOOP;
END;
$$;
