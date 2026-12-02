# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P27. Class 3: a revocation (design §3.1, ledger kind portal.grant).
# Pass beyond the common conditions (inventory §10, "Grant revoked once in
# effect, two ledger rows"): while cut off, both sites revoke one view grant;
# after heal the grant is revoked at both sites and each site's ledger holds
# both revocations.
#
# Driven by: SQL in the shape of the registry's RevokeGrant
# (ops/goat-zenoh-portal/internal/registry/grants.go), the write behind
# POST /api/access/grants/{id}/revoke: an in-place update of status, keeping
# the first revoked_at and revoked_by. Before the cut A records the grant. With
# the design's ledger in portal_registry (goat_revoke), each revocation also
# writes its ledger row.

GRANT="grant-$(xid)"
# Both sites update one row; B's, the later, is kept by last write.
EXPECT="b portal_registry resolution grants update_update:keep_local 1"

seed() {
  reg a "INSERT INTO grants (id, grantee_kind, grantee_id, producer, granted_by, effective_from, created_at)
         VALUES ('$GRANT', 'org', 'harness-org', 'harness-producer', 'partition-harness', $(now_s), $(now_s));"
}
revoke() { # revoke <site>
  if [[ "$(reg "$1" "SELECT to_regproc('goat_revoke') IS NOT NULL;")" == t ]]; then
    reg "$1" "SELECT goat_revoke('portal.grant', '$GRANT', 'site_$1');" > /dev/null
  fi
  reg "$1" "UPDATE grants SET status = 'revoked', revoked_at = COALESCE(revoked_at, $(now_s)),
              revoked_by = COALESCE(revoked_by, 'site_$1') WHERE id = '$GRANT';"
}
write_a() { revoke a; }
write_b() { sleep 1; revoke b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: status of $GRANT" "$(reg "$s" "SELECT status FROM grants WHERE id = '$GRANT';")" revoked
    expect_eq "$s: ledger rows for $GRANT" "$(reg_ledger "$s" portal.grant "$GRANT")" 2
  done
}
