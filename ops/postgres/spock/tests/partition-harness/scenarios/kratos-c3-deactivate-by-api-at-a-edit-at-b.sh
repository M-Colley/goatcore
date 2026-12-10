# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C44, K4. Class 3: a deactivation is a revocation, ADR 1193 ledger
# (kratos.identity), recorded from Kratos's own write by goat_capture_identities.
#
# Site B owns the identity. Cut off: A, not the owner, deactivates it the way
# the id console's PatchState (C44, `POST /users/{id}/state`) does, a JSON
# `PATCH /admin/identities/{id}` replacing /state with inactive at A's Kratos,
# which also deletes and inserts the identity's credential rows (F-590); B,
# the owner, a second later, edits a trait through its Kratos.
# Pass beyond the common conditions: inactive at both sites, through the
# store and the API; B's edit kept; one revoke event in the ledger at each
# site; and the identity's credential rows (identity_credentials,
# identity_credential_identifiers) the same at both sites. Its sibling
# kratos-c3-deactivate-at-a-edit-at-b writes the revocation through the
# ledger instead.

EMAIL="k4api-$RUN@harness.test"
# The crossing: A's PATCH /state deleted and inserted the credential rows;
# B's edit, a save of the whole identity, replaced them again. B's save cannot
# apply at A (A's identifier insert holds the key; the transaction is
# discarded there), and B's row update meets A's (keep_local at B). B, the
# owner, then re-issues the identity: A drops its own rows first, so the
# owner's deletes find nothing (delete_delete:skip at A and B).
EXPECT="
a kratos exception identities UPDATE:other 1
a kratos exception identity_credential_identifiers DELETE:other 1
a kratos exception identity_credential_identifiers INSERT:unique 1
a kratos exception identity_credentials DELETE:other 1
a kratos exception identity_credentials INSERT:other 1
a kratos resolution identity_credential_identifiers delete_delete:skip 2
a kratos resolution identity_credentials delete_delete:skip 1
b kratos resolution identities update_update:keep_local 1
b kratos resolution identity_credential_identifiers delete_delete:skip 1
b kratos resolution identity_credentials delete_delete:skip 1
"

seed() { kratos_create b "$EMAIL" "K4 API person" > "$SCRATCH/id"; }
write_a() { kapi a PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/state","value":"inactive"}]' >/dev/null; }
write_b() { sleep 1; kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"K4 API edited at B"}]' >/dev/null; }

# The identity's rows of one credential table at site $1, each as the md5 of
# the whole row, in id order.
credentials() {
  kr "$1" "SELECT coalesce(string_agg(md5(c::text), ',' ORDER BY c.id), '') FROM identity_credentials c WHERE c.identity_id = '$(cat "$SCRATCH/id")';"
}
identifiers() {
  kr "$1" "SELECT coalesce(string_agg(md5(ci::text), ',' ORDER BY ci.id), '') FROM identity_credential_identifiers ci JOIN identity_credentials c ON c.id = ci.identity_credential_id WHERE c.identity_id = '$(cat "$SCRATCH/id")';"
}

check() {
  local id; id=$(cat "$SCRATCH/id")
  for s in a b; do
    expect_eq "$s: identity state"         "$(kr "$s" "SELECT state FROM identities WHERE id='$id';")" inactive
    expect_eq "$s: state through the API"  "$(kapi "$s" GET "/admin/identities/$id" | jq -r .state)" inactive
    expect_eq "$s: name"                   "$(kname "$s" "$id")" "K4 API edited at B"
    expect_eq "$s: revoke events in the ledger" \
      "$(kr "$s" "SELECT count(*) FROM goat_revocations WHERE kind='kratos.identity' AND subject_id='$id' AND action='revoke';")" 1
    expect_eq "$s: a password credential" \
      "$(kr "$s" "SELECT count(*) FROM identity_credentials c JOIN identity_credential_types t ON t.id = c.identity_credential_type_id WHERE c.identity_id='$id' AND t.name='password';")" 1
  done
  expect_eq "b: identity_credentials rows are a's" "$(credentials b)" "$(credentials a)"
  expect_eq "b: identity_credential_identifiers rows are a's" "$(identifiers b)" "$(identifiers a)"
}
