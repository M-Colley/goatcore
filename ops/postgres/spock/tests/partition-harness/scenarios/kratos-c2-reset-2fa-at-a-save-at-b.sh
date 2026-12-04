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
#
# Built by the owner's re-assert after heal (island-mode-write-inventory.md
# section 11): A, which rejected B's credential rows, re-issues the identity,
# and B takes A's rows whole.

EMAIL="o3-$RUN@harness.test"
# The crossing: B's save deleted credential ids A had already replaced
# (delete_delete:skip at A), and A's save cannot apply at B (B's identifier
# insert holds the key; the transaction is discarded there). A, the owner,
# then re-issues the identity: B drops its own rows first, so the owner's
# deletes find nothing (delete_delete:skip at B).
EXPECT="
a kratos resolution identity_credential_identifiers delete_delete:skip 1
a kratos resolution identity_credentials delete_delete:skip 2
b kratos exception identities UPDATE:other 1
b kratos exception identity_credential_identifiers DELETE:other 1
b kratos exception identity_credential_identifiers INSERT:unique 1
b kratos exception identity_credentials DELETE:other 2
b kratos exception identity_credentials INSERT:other 1
b kratos resolution identities update_update:keep_local 1
b kratos resolution identity_credential_identifiers delete_delete:skip 2
b kratos resolution identity_credentials delete_delete:skip 2
"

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
