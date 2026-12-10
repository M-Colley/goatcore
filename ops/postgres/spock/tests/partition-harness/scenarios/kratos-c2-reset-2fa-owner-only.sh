# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C46. ADR 1205 D6: a person's second factor is reset only at the site
# that owns the identity (metadata_admin.owner_site, D5); any other site's
# reset is refused, naming the owner. One site only: the record's owner.
#
# Driven by: Kratos's admin API, `DELETE /admin/identities/{id}/credentials/
# lookup_secret`, as the id console's reset-2fa sends it. A owns the identity,
# which holds a password and a set of lookup secrets (written at A as Kratos
# stores them). While cut off (or inside the replication delay) B tries the
# reset; after heal B tries again, then A resets.
#
# Pass beyond the common conditions: B's reset is refused before and after
# heal and the lookup secrets are still at both sites after it; A's reset
# removes them at both sites; the password is kept at both sites throughout.

EMAIL="c46-$RUN@harness.test"
EXPECT=""

kcode() { # kcode <site> <METHOD> <path>  -> the HTTP status of Kratos's admin API
  local port="KRATOS_ADMIN_$1"
  curl -s -o /dev/null -w '%{http_code}' -X "$2" "http://127.0.0.1:${!port}$3"
}
creds() { # creds <site>  -> the identity's credential types, sorted
  kr "$1" "SELECT string_agg(t.name, ',' ORDER BY t.name) FROM identity_credentials c
             JOIN identity_credential_types t ON t.id = c.identity_credential_type_id
            WHERE c.identity_id = '$(cat "$SCRATCH/id")';"
}
wait_for() { # wait_for <what> <command...>  -> ok once the command succeeds, within 40 s
  local _
  for _ in $(seq 1 40); do
    if "${@:2}"; then ok "$1"; return 0; fi
    sleep 1
  done
  fail "$1: not within 40 s"
}
creds_are() { [[ "$(creds "$1")" == "$2" ]]; } # creds_are <site> <types>
reset_at() { kcode "$1" DELETE "/admin/identities/$(cat "$SCRATCH/id")/credentials/lookup_secret"; }

seed() {
  local id; id=$(kratos_create a "$EMAIL" "C46 person"); echo "$id" > "$SCRATCH/id"
  kr a "INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, nid, created_at, updated_at, version)
        SELECT gen_random_uuid(), '{\"recovery_codes\":[{\"code\":\"c46a-harness\"},{\"code\":\"c46b-harness\"}]}'::json,
               t.id, i.id, i.nid, now(), now(), 0
          FROM identities i, identity_credential_types t
         WHERE i.id = '$id' AND t.name = 'lookup_secret';" >/dev/null
  wait_for "b: the lookup secrets arrived" creds_are b lookup_secret,password
}
write_a() { :; }
write_b() { reset_at b > "$SCRATCH/b-before"; }
after_heal() { reset_at b > "$SCRATCH/b-after"; }

check() {
  local when code s
  for when in before after; do
    code=$(cat "$SCRATCH/b-$when")
    if [[ "$code" == 2* ]]; then fail "b $when heal: the reset was accepted ($code)"
    else ok "b $when heal: the reset is refused ($code)"; fi
  done
  for s in a b; do expect_eq "$s: credentials after B's resets" "$(creds "$s")" "lookup_secret,password"; done
  expect_eq "a: the owner's reset" "$(reset_at a)" "204"
  wait_for "b: the owner's reset arrived" creds_are b password
  for s in a b; do expect_eq "$s: credentials after the owner's reset" "$(creds "$s")" "password"; done
}
