# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C45, K5. Class 3: a delete is a revocation, ADR 1193 ledger
# (kratos.identity.deleted), recorded from Kratos's own delete by
# goat_capture_identities.
#
# Site B owns the identity. Cut off: A, not the owner, deletes it the way the
# id console's DeleteIdentity (C45, `POST /users/{id}/delete`) does,
# `DELETE /admin/identities/{id}` at A's Kratos; B, the owner, a second later,
# edits a trait. Pass beyond the common conditions: one delete event in the
# ledger at each site, and no identity, credential, identifier or address row
# survives at either site. Its sibling kratos-c3-delete-at-a-edit-at-b writes
# the revocation through the ledger instead.

EMAIL="k5api-$RUN@harness.test"
# B's cut-off edit reaches A after A deleted the identity: its row changes
# find nothing to change and are logged, and the guard drops its re-issued
# rows; A's delete reaches B after B replaced the credential rows, so its
# deletes find nothing there (delete_delete:skip at B).
EXPECT="a kratos exception identities UPDATE:other 1
a kratos exception identity_credential_identifiers DELETE:other 1
a kratos exception identity_credential_identifiers INSERT:other 1
a kratos exception identity_credentials DELETE:other 1
a kratos exception identity_credentials INSERT:other 1
a kratos resolution identity_credential_identifiers delete_delete:skip 1
a kratos resolution identity_credentials delete_delete:skip 1
b kratos resolution identity_credential_identifiers delete_delete:skip 1
b kratos resolution identity_credentials delete_delete:skip 1"

seed() { kratos_create b "$EMAIL" "K5 API person" > "$SCRATCH/id"; }
write_a() { kapi a DELETE "/admin/identities/$(cat "$SCRATCH/id")" >/dev/null; }
write_b() { sleep 1; kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"K5 API edited at B"}]' >/dev/null; }

check() {
  local id; id=$(cat "$SCRATCH/id")
  for s in a b; do
    expect_eq "$s: delete events in the ledger" \
      "$(kr "$s" "SELECT count(*) FROM goat_revocations WHERE kind='kratos.identity.deleted' AND subject_id='$id' AND action='revoke';")" 1
    expect_eq "$s: identity rows"      "$(kr "$s" "SELECT count(*) FROM identities WHERE id='$id';")" 0
    expect_eq "$s: credential rows"    "$(kr "$s" "SELECT count(*) FROM identity_credentials WHERE identity_id='$id';")" 0
    expect_eq "$s: identifier rows"    "$(kr "$s" "SELECT count(*) FROM identity_credential_identifiers WHERE identifier='$EMAIL';")" 0
    expect_eq "$s: address rows"       "$(kr "$s" "SELECT (SELECT count(*) FROM identity_verifiable_addresses WHERE identity_id='$id')
                                                         + (SELECT count(*) FROM identity_recovery_addresses WHERE identity_id='$id');")" 0
  done
}
