#!/usr/bin/env bash
# ops/netbird-loadtest/stack/seed-policy.sh — give the load test's scratch
# account one group and one accept policy between that group's members.
#
# Load-test scratch store only: run.sh calls it against the throwaway Postgres
# of stack/compose.yml, which `docker compose down -v` deletes at the end of
# the run. A goatnet's policies come from its declared ACL through the API
# (ADR 1185); this file is on the allow list of ops/ci/check-no-default-allow.sh
# for that reason and no other. The group is not `All`, so the policy is not a
# default All->All.
#
# Every column management scans into a non-nullable field is set: a NULL
# policy_rules.description fails every peer login ("cannot scan NULL"). From
# NetBird 0.78 groups and policies carry public_id, which management reads as
# non-null and backfills only when it starts with migrations on; the store's
# groups and policies get one here where the column exists, the account's All
# group included.
#
# Usage: seed-policy.sh <account_id>   (prints the group id)
set -euo pipefail
acct="${1:?usage: seed-policy.sh <account_id>}"
gid="pqcload$(openssl rand -hex 6)"
pol="pqcpol$(openssl rand -hex 6)"
rule="pqcrul$(openssl rand -hex 6)"
sudo -n docker exec -i pqcload-postgres-a-1 psql -v ON_ERROR_STOP=1 -q -U postgres -d netbird > /dev/null <<SQL
BEGIN;
INSERT INTO groups (id, account_id, name, issued) VALUES ('$gid', '$acct', 'pqc-loadtest', 'api');
INSERT INTO policies (id, account_id, name, description, enabled, source_posture_checks)
  VALUES ('$pol', '$acct', 'pqc-loadtest mesh', 'load-test scratch store', true, '[]');
INSERT INTO policy_rules (id, policy_id, name, description, enabled, action, destinations, sources, bidirectional, protocol, ports)
  VALUES ('$rule', '$pol', 'pqc-loadtest mesh', '', true, 'accept', '["$gid"]', '["$gid"]', true, 'all', '[]');
DO \$pid\$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['groups', 'policies'] LOOP
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid = pg_catalog.to_regclass('public.' || t)
               AND attname = 'public_id' AND NOT attisdropped) THEN
      EXECUTE format('UPDATE public.%I SET public_id = substr(md5(random()::text || clock_timestamp()::text || id), 1, 20)
                      WHERE account_id = %L AND (public_id IS NULL OR public_id = %L)', t, '$acct', '');
    END IF;
  END LOOP;
END \$pid\$;
UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$acct';
COMMIT;
SQL
echo "$gid"
