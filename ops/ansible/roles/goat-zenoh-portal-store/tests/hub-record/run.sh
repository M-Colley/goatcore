#!/usr/bin/env bash
# tasks/hub-record.yml against a real Postgres (a throwaway container): it
# records the hub and epoch the play names, and this site's name (portal_site,
# trimmed, else goatnet_site), fails where a hub has no site name, reports a change only when the
# record changes, replaces it on a re-run, empties it when goatnet_hub_site is
# unset (the site's name when goatnet_site is), lets only portal_db_user call the readers and take the
# enrolment writers' mark, which runs as a role that cannot log in, leaves the login that owns
# the database unable to read or write the table, and fails where that login
# made the schema first, resolves names only through pg_catalog, and fails
# where the role it connects as is not the database's bootstrap role. Each
# case's own result is checked.
set -u
cd "$(dirname "$0")" || exit 1
DOCKER="$(command -v docker)" || { echo "SKIP: no docker"; exit 0; }
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
PG="hub-record-test-$$"
export HUB_RECORD_DOCKER="$DOCKER" HUB_RECORD_PG="$PG"
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
trap '"$DOCKER" rm -f "$PG" "$PG-boot" >/dev/null 2>&1' EXIT
"$DOCKER" run -d --name "$PG" -e POSTGRES_PASSWORD=hub-record-test "${HUB_RECORD_IMAGE:-postgres:16}" >/dev/null || exit 1
for _ in $(seq 60); do "$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
sql() { "$DOCKER" exec -i "$PG" psql -U "${2:-postgres}" -d portal_registry -tAXq -c "$1" 2>&1; }
"$DOCKER" exec "$PG" psql -U postgres -qc "CREATE ROLE portal LOGIN" -c "CREATE ROLE other LOGIN" \
  -c "CREATE DATABASE portal_registry OWNER portal" -c "CREATE DATABASE portal_early OWNER portal" >/dev/null || exit 1
# The portal's login owns portal_registry. It points the database's
# search_path at public first and puts a function there with the name of one
# the record task calls; the task's session must never call it.
"$DOCKER" exec -i "$PG" psql -U portal -d portal_registry -v ON_ERROR_STOP=1 -q >/dev/null <<'SQL' || exit 1
CREATE TABLE public.goat_t_calls (name text);
CREATE FUNCTION public.to_regprocedure(p text) RETURNS regprocedure LANGUAGE sql AS $f$
  INSERT INTO public.goat_t_calls VALUES ('to_regprocedure');
  SELECT NULL::regprocedure;
$f$;
ALTER DATABASE portal_registry SET search_path = public, pg_catalog;
SQL
fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
play() { ansible-playbook -i localhost, playbook.yml "$@" > "$PG.log" 2>&1 || { sed -n '1,200p' "$PG.log"; fail=1; }; }
changed() { grep -Eo 'changed=[0-9]+' "$PG.log" | tail -1; }
E=0123456789abcdef0123456789abcdef
play -e goatnet_hub_site=site_a -e goatnet_hub_epoch=$E -e goatnet_site=site_a
check "records the hub and epoch" "site_a|$E" "$(sql 'SELECT site, epoch FROM goat_installer.hub')"
check "the first run reports a change" "changed=1" "$(changed)"
play -e goatnet_hub_site=site_a -e goatnet_hub_epoch=$E -e goatnet_site=site_a
check "the same run again reports none" "changed=0" "$(changed)"
play -e goatnet_hub_site=site_b -e goatnet_site=site_b
check "a re-run replaces the record" "site_b|" "$(sql 'SELECT site, coalesce(epoch, $$$$) FROM goat_installer.hub')"
check "the readers return it" "site_b" "$(sql 'SELECT goat_installer.hub_site()' portal)"
o="$(sql 'SELECT goat_installer.hub_site()' other)"
check "another login cannot call them" "denied" "$([[ "$o" == *"permission denied"* ]] && echo denied || echo "$o")"
w="$(sql "UPDATE goat_installer.hub SET site = 'site_c'" portal)"
check "the database owner's login cannot write it" "denied" "$([[ "$w" == *"permission denied"* ]] && echo denied || echo "$w")"
r="$(sql 'SELECT site FROM goat_installer.hub' portal)"
check "the database owner's login cannot read the table" "denied" "$([[ "$r" == *"permission denied"* ]] && echo denied || echo "$r")"
play -e goatnet_hub_site=site_a -e goatnet_site=site_b
check "records this site's name" "site_b" "$(sql 'SELECT name FROM goat_installer.site')"
play -e goatnet_hub_site=site_a -e goatnet_site=site_b
check "the same site again reports no change" "changed=0" "$(changed)"
play -e goatnet_hub_site=site_a -e goatnet_site=site_c
check "a change of the site alone reports a change" "changed=1" "$(changed)"
check "and records it" "site_c" "$(sql 'SELECT name FROM goat_installer.site')"
play -e goatnet_hub_site=site_a -e goatnet_site=site_c -e '{"portal_site": " site_d "}'
check "portal_site, trimmed, is the name recorded" "site_d" "$(sql 'SELECT name FROM goat_installer.site')"
if ansible-playbook -i localhost, playbook.yml -e goatnet_hub_site=site_a > "$PG.log" 2>&1; then
  echo "  FAIL a hub with no site name is accepted"; fail=1
elif grep -q 'goatnet_site is' "$PG.log"; then
  echo "  ok   a hub with no site name fails the task"
else
  echo "  FAIL the task failed, but not on the missing site name"; sed -n '1,120p' "$PG.log"; fail=1
fi
check "and leaves the record as it was" "site_d" "$(sql 'SELECT name FROM goat_installer.site')"
play -e goatnet_hub_site=site_a -e goatnet_site=site_b
check "the site reader returns it" "site_b" "$(sql 'SELECT goat_installer.site_name()' portal)"
o="$(sql 'SELECT goat_installer.site_name()' other)"
check "another login cannot call the site reader" "denied" "$([[ "$o" == *"permission denied"* ]] && echo denied || echo "$o")"
w="$(sql "UPDATE goat_installer.site SET name = 'site_c'" portal)"
check "the database owner's login cannot write the site record" "denied" "$([[ "$w" == *"permission denied"* ]] && echo denied || echo "$w")"
m="$(sql 'SELECT goat_installer.enrolment_mark(); SELECT goat_installer.enrolment_marked();' portal | tail -1)"
check "the portal's login takes the enrolment writers' mark" "t" "$m"
o="$(sql 'SELECT goat_installer.enrolment_mark()' other)"
check "another login cannot take the mark" "denied" "$([[ "$o" == *"permission denied"* ]] && echo denied || echo "$o")"
w="$(sql 'INSERT INTO goat_installer.enrolment_marks VALUES (pg_backend_pid(), pg_current_xact_id())' portal)"
check "the database owner's login cannot write a mark itself" "denied" "$([[ "$w" == *"permission denied"* ]] && echo denied || echo "$w")"
l="$(sql 'SELECT 1' goat_installer_mark)"
check "the mark's role cannot log in" "no login" "$([[ "$l" == *"not permitted to log in"* ]] && echo 'no login' || echo "$l")"
play
check "goatnet_hub_site unset empties it" "0" "$(sql 'SELECT count(*) FROM goat_installer.hub')"
check "goatnet_site unset empties the site record" "0" "$(sql 'SELECT count(*) FROM goat_installer.site')"
"$DOCKER" exec "$PG" psql -U portal -d portal_early -qc "CREATE SCHEMA goat_installer" >/dev/null || fail=1
if ansible-playbook -i localhost, playbook.yml -e portal_db_name=portal_early -e goatnet_hub_site=site_a -e goatnet_site=site_a > "$PG.log" 2>&1; then
  echo "  FAIL a schema the portal's login made first is accepted"; fail=1
elif grep -q 'owned by portal' "$PG.log"; then
  echo "  ok   a schema the portal's login made first fails the task"
else
  echo "  FAIL the task failed, but not on the owner"; sed -n '1,120p' "$PG.log"; fail=1
fi
check "the task's session called nothing in public" "0" "$(sql 'SELECT count(*) FROM public.goat_t_calls')"
# A container whose bootstrap role is not postgres: there postgres is an
# ordinary login with CREATE on the database, and the task must fail.
"$DOCKER" run -d --name "$PG-boot" -e POSTGRES_USER=boot -e POSTGRES_PASSWORD=hub-record-test "${HUB_RECORD_IMAGE:-postgres:16}" >/dev/null || exit 1
for _ in $(seq 60); do "$DOCKER" exec "$PG-boot" pg_isready -h 127.0.0.1 -U boot >/dev/null 2>&1 && break; sleep 1; done
"$DOCKER" exec "$PG-boot" psql -U boot -d boot -qc "CREATE ROLE portal LOGIN" -c "CREATE ROLE postgres LOGIN" \
  -c "CREATE DATABASE portal_registry OWNER portal" -c "GRANT CREATE ON DATABASE portal_registry TO postgres" >/dev/null || exit 1
if HUB_RECORD_PG="$PG-boot" ansible-playbook -i localhost, playbook.yml -e goatnet_hub_site=site_a -e goatnet_site=site_a > "$PG.log" 2>&1; then
  echo "  FAIL a role that is not the bootstrap role installs the record"; fail=1
elif grep -q "installed by the database's bootstrap role" "$PG.log"; then
  echo "  ok   a role that is not the bootstrap role fails the task"
else
  echo "  FAIL the task failed, but not on the installing role"; sed -n '1,120p' "$PG.log"; fail=1
fi
rm -f "$PG.log"
exit "$fail"
