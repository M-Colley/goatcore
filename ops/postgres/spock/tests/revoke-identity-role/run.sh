#!/usr/bin/env bash
# goat_revoke_identity and its two roles (revocation-guard/kratos.sql).
#
# One postgres-spock node with the Kratos tables the function's chain reads,
# cut down to the columns it touches. Checks, as goat_identity_revoker:
#   - one call sets the identity inactive, ends its sessions and records one
#     kratos.identity revocation, and leaves its credential rows as they were;
#   - a second call records nothing more; an unknown identity is false;
#   - the role cannot read or write a Kratos table, cannot call goat_revoke
#     with another kind, and cannot reinstate;
#   - goat_identity_revoke_owner, which runs the function, cannot log in;
#   - given its login by ory-narrow-repset's own tasks (read from per_db.yml),
#     on the image's own postgresql.conf and pg_hba.conf as production runs
#     them, goat_identity_revoker connects by password over the network to
#     kratos only, still only revokes, and the server log never holds the
#     password.
#
#   IMAGE=postgres-spock:smoke ./run.sh
#
# GOAT_RUN_AFTER_LOGIN, when set, is run with bash, in the directory run.sh was
# started from, once the role has its login,
# with GOAT_TEST_KRATOS_REVOKER_DSN and GOAT_TEST_KRATOS_IDENTITY naming this
# database and its identity (goat-cli-pr.yml runs the CLI's revoker test so).

set -euo pipefail
CALLER_DIR="$PWD"
cd "$(dirname "$0")"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
NAME="revoke-identity-role-$$"
GUARD="../../revocation-guard/kratos.sql"
PER_DB="../../../../ansible/roles/ory-narrow-repset/tasks/per_db.yml"
WORK="$(mktemp -d)"

# shellcheck disable=SC2329  # run by the EXIT trap
cleanup() { docker rm -fv "$NAME" >/dev/null 2>&1 || true; rm -r "$WORK"; }
trap cleanup EXIT

# The configuration production loads (ops/compose/mgmt-host/docker-compose.yml):
# its pg_hba.conf admits only named users from the network, and it logs DDL.
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=unused "$IMAGE" \
  postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
for _ in $(seq 1 60); do
  if docker exec "$NAME" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then break; fi
  sleep 1
done
sleep 2
for _ in $(seq 1 30); do
  if docker exec "$NAME" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then break; fi
  sleep 1
done

q() { docker exec -i "$NAME" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$1"; }
as_revoker() { # as_revoker <sql>  -> its output, or "refused: <first line of the error>"
  local out
  if out="$(docker exec -i "$NAME" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -tAXq \
              -c "SET ROLE goat_identity_revoker; $1" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(echo "$out" | head -1)"
  fi
}
fail=0
expect() { # expect <label> <got> <want>
  if [[ "$2" == "$3" ]]; then echo "ok    $1"; else echo "FAIL  $1: got '$2', want '$3'"; fail=1; fi
}
expect_refused() { # expect_refused <label> <got> [<reason the refusal must name>]
  if [[ "$2" == refused:* && "$2" == *"${3:-}"* ]]; then echo "ok    $1 ($2)"; else echo "FAIL  $1: not refused${3:+ for \"$3\"}: '$2'"; fail=1; fi
}

if [[ "$(docker exec "$NAME" psql -U postgres -tAXc "SELECT 1 FROM pg_database WHERE datname = 'kratos';")" != 1 ]]; then
  docker exec "$NAME" psql -U postgres -qc 'CREATE DATABASE kratos;'
fi
q "CREATE EXTENSION IF NOT EXISTS spock;"
q "CREATE TABLE identities (id uuid PRIMARY KEY, nid uuid, schema_id text, traits jsonb NOT NULL DEFAULT '{}',
                            metadata_public jsonb, state text NOT NULL DEFAULT 'active', state_changed_at timestamptz,
                            updated_at timestamptz NOT NULL DEFAULT now());
   CREATE TABLE identity_credentials (id uuid PRIMARY KEY, identity_id uuid NOT NULL, config jsonb NOT NULL DEFAULT '{}');
   CREATE TABLE identity_credential_identifiers (id uuid PRIMARY KEY, identity_credential_id uuid NOT NULL, identifier text NOT NULL);
   CREATE TABLE sessions (id uuid PRIMARY KEY, identity_id uuid NOT NULL, issued_at timestamp NOT NULL DEFAULT now());"
docker exec -i "$NAME" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q < "$GUARD"

ID=11111111-1111-4111-8111-111111111111
q "INSERT INTO identities (id, traits) VALUES ('$ID', '{\"email\": \"ada@example.org\"}');
   INSERT INTO identity_credentials (id, identity_id) VALUES ('22222222-2222-4222-8222-222222222222', '$ID');
   INSERT INTO identity_credential_identifiers (id, identity_credential_id, identifier)
     VALUES ('33333333-3333-4333-8333-333333333333', '22222222-2222-4222-8222-222222222222', 'ada@example.org');
   INSERT INTO sessions (id, identity_id) VALUES ('44444444-4444-4444-8444-444444444444', '$ID');"
creds() { q "SELECT md5(string_agg(c.id::text || i.id::text || i.identifier, ',')) FROM identity_credentials c
               JOIN identity_credential_identifiers i ON i.identity_credential_id = c.id WHERE c.identity_id = '$ID';"; }
before="$(creds)"

echo "== revoke as goat_identity_revoker"
expect "goat_revoke_identity" "$(as_revoker "SELECT goat_revoke_identity('$ID', 'onboard-runner');")" t
expect "identity state" "$(q "SELECT state FROM identities WHERE id = '$ID';")" inactive
expect "sessions left" "$(q "SELECT count(*) FROM sessions WHERE identity_id = '$ID';")" 0
expect "kratos.identity revocations" "$(q "SELECT count(*) FROM goat_revocations WHERE kind = 'kratos.identity' AND subject_id = '$ID';")" 1
expect "credential rows unchanged" "$(creds)" "$before"
expect "second call" "$(as_revoker "SELECT goat_revoke_identity('$ID', 'onboard-runner');")" t
expect "kratos.identity revocations after a second call" \
  "$(q "SELECT count(*) FROM goat_revocations WHERE kind = 'kratos.identity' AND subject_id = '$ID';")" 1
expect "unknown identity" "$(as_revoker "SELECT goat_revoke_identity('55555555-5555-4555-8555-555555555555', 'onboard-runner');")" f
expect_refused "an actor with a line break" "$(as_revoker "SELECT goat_revoke_identity('$ID', E'a\\nb');")"

echo "== what goat_identity_revoker cannot do"
expect_refused "SELECT identities" "$(as_revoker "SELECT count(*) FROM identities;")"
expect_refused "UPDATE identities" "$(as_revoker "UPDATE identities SET state = 'active';")"
expect_refused "SELECT identity_credentials" "$(as_revoker "SELECT count(*) FROM identity_credentials;")"
expect_refused "SELECT goat_revocations" "$(as_revoker "SELECT count(*) FROM goat_revocations;")"
expect_refused "goat_revoke, another kind" "$(as_revoker "SELECT goat_revoke('kratos.identity.deleted', '$ID', 'x');")"
expect_refused "goat_reinstate" "$(as_revoker "SELECT goat_reinstate('kratos.identity', '$ID', 'x');")"
expect_refused "goat_reinstate_identity" "$(as_revoker "SELECT goat_reinstate_identity('$ID', 'x');")"
expect "identity still inactive" "$(q "SELECT state FROM identities WHERE id = '$ID';")" inactive

echo "== the function's owner"
expect "goat_identity_revoke_owner can log in" "$(q "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'goat_identity_revoke_owner';")" f
expect "goat_identity_revoker can log in (before the deployment grants it)" \
  "$(q "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'goat_identity_revoker';")" f
expect "function is SECURITY DEFINER with a pinned search_path" \
  "$(q "SELECT prosecdef::text || ' ' || array_to_string(proconfig, ',') FROM pg_proc WHERE proname = 'goat_revoke_identity';")" \
  "true search_path=public, pg_temp"

echo "== the deployment's login, given by ory-narrow-repset's own tasks"
# role_task <name>: that per_db.yml task's shell, for this container and a
# password file here in place of /etc/goat/kratos-revoker.env.
role_task() {
  python3 - "$PER_DB" "$1" "$NAME" "$WORK/kratos-revoker.env" <<'PY'
import sys, yaml
path, name, container, env = sys.argv[1:]
t = next(t for t in yaml.safe_load(open(path)) if t.get("name") == name)
print(t["ansible.builtin.shell"]["cmd"]
      .replace("{{ ory_spock_postgres_container }}", container)
      .replace("/etc/goat/kratos-revoker.env", env))
PY
}
PW="$(openssl rand -hex 32)"
printf 'GOAT_KRATOS_REVOKER_PASSWORD=%s\n' "$PW" > "$WORK/kratos-revoker.env"
# Each task's text is read into a variable first, so a task that is not found stops the run.
LOGIN_TASK="$(role_task "ory-narrow-repset | give the revoker its login from this site's password")"
HBA_TASK="$(role_task "ory-narrow-repset | pg_hba.conf admits the revoker to kratos only")"
sh -c "$LOGIN_TASK"
expect "the login task gives the revoker a login" \
  "$(q "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'goat_identity_revoker';")" t
# The image may predate the revoker's pg_hba.conf line: take it out, so the
# task is seen to put it back.
docker exec -u 0 "$NAME" sed -i '/goat_identity_revoker/d' /etc/postgresql/pg_hba.conf
expect "the hba task adds the revoker's line" "$(sh -c "$HBA_TASK")" added
expect "the hba task adds it once" "$(sh -c "$HBA_TASK")" ""
expect "pg_hba.conf holds one revoker line" \
  "$(docker exec "$NAME" grep -c goat_identity_revoker /etc/postgresql/pg_hba.conf)" 1
expect "the server log never holds the password" "$(docker logs "$NAME" 2>&1 | grep -c "$PW" || true)" 0
expect "the server log never holds the statement" \
  "$(docker logs "$NAME" 2>&1 | grep -c 'ALTER ROLE goat_identity_revoker' || true)" 0
ADDR="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$NAME" | awk '{print $1}')"
by_password() { # by_password <password> <sql> [<database>]  -> output, or "refused: <first line>"
  local out
  if out="$(docker exec -i -e PGPASSWORD="$1" "$NAME" psql -X -v ON_ERROR_STOP=1 -tAq \
              "host=$ADDR port=5432 dbname=${3:-kratos} user=goat_identity_revoker" -c "$2" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(echo "$out" | head -1)"
  fi
}
expect_refused "login with a wrong password" "$(by_password "${PW}x" "SELECT 1;")" "password authentication failed"
expect_refused "login to another database" "$(by_password "$PW" "SELECT 1;" postgres)" "no pg_hba.conf entry"
expect "goat_revoke_identity over the network" "$(by_password "$PW" "SELECT goat_revoke_identity('$ID', 'onboard-runner');")" t
expect_refused "SELECT identities over the network" "$(by_password "$PW" "SELECT count(*) FROM identities;")" "permission denied"
expect_refused "goat_reinstate_identity over the network" "$(by_password "$PW" "SELECT goat_reinstate_identity('$ID', 'x');")" "permission denied"

if [[ -n "${GOAT_RUN_AFTER_LOGIN:-}" ]]; then
  echo "== GOAT_RUN_AFTER_LOGIN, with this database as goat_identity_revoker"
  if GOAT_TEST_KRATOS_REVOKER_DSN="host=$ADDR port=5432 dbname=kratos user=goat_identity_revoker password=$PW connect_timeout=5" \
     GOAT_TEST_KRATOS_IDENTITY="$ID" bash -c "cd \"\$1\" && $GOAT_RUN_AFTER_LOGIN" hook "$CALLER_DIR"; then
    echo "ok    GOAT_RUN_AFTER_LOGIN"
  else
    echo "FAIL  GOAT_RUN_AFTER_LOGIN"; fail=1
  fi
fi

echo "== reapplying kratos.sql keeps the grants"
docker exec -i "$NAME" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q < "$GUARD"
expect "the login survives a reapply" "$(q "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'goat_identity_revoker';")" t
expect "goat_revoke_identity after reapply" "$(as_revoker "SELECT goat_revoke_identity('$ID', 'onboard-runner');")" t

exit "$fail"
