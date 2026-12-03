# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C46. ADR 1205 D6: a person's second factor is reset only at the owner,
# and the reset holds at every site. Kratos saves an identity by deleting and
# inserting every credential row, with new ids, so another site's save (a
# group removal, which any site may make) inserts the second factor it still
# holds.
#
# Driven by: Kratos's admin API at both sites: at A `DELETE /admin/identities/
# {id}/credentials/lookup_secret`, as the id console's reset-2fa sends it; at
# B, a second later, a JSON PATCH removing a group. A owns the identity, which
# holds a password and a set of lookup secrets.
#
# Pass beyond the common conditions: the lookup secrets are gone at both
# sites after heal, the password is kept at both, and the group removal holds
# at both.

EMAIL="o3-$RUN@harness.test"
EXPECT=""

creds() { # creds <site>  -> the identity's credential types, sorted
  kr "$1" "SELECT string_agg(t.name, ',' ORDER BY t.name) FROM identity_credentials c
             JOIN identity_credential_types t ON t.id = c.identity_credential_type_id
            WHERE c.identity_id = '$(cat "$SCRATCH/id")';"
}

seed() {
  local id i; id=$(kratos_create a "$EMAIL" "O3 person" '{"groups":["HARNESS-O3-OLD","HARNESS-O3-KEEP"]}'); echo "$id" > "$SCRATCH/id"
  kr a "INSERT INTO identity_credentials (id, config, identity_credential_type_id, identity_id, nid, created_at, updated_at, version)
        SELECT gen_random_uuid(), '{\"recovery_codes\":[{\"code\":\"o3a-harness\"},{\"code\":\"o3b-harness\"}]}'::json,
               t.id, i.id, i.nid, now(), now(), 0
          FROM identities i, identity_credential_types t
         WHERE i.id = '$id' AND t.name = 'lookup_secret';" >/dev/null
  for i in $(seq 1 40); do [[ "$(creds b)" == lookup_secret,password ]] && break; sleep 1; done
}
write_a() { kapi a DELETE "/admin/identities/$(cat "$SCRATCH/id")/credentials/lookup_secret" >/dev/null; }
write_b() {
  sleep 1
  kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" \
    '[{"op":"replace","path":"/metadata_public/groups","value":["HARNESS-O3-KEEP"]}]' >/dev/null
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: credentials" "$(creds "$s")" password
    expect_eq "$s: groups" "$(kr "$s" "SELECT metadata_public->'groups' FROM identities WHERE id='$(cat "$SCRATCH/id")';")" '["HARNESS-O3-KEEP"]'
  done
}
