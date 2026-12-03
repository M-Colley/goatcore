# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P27. Class 3: a revocation (design §3.1, ledger kind portal.grant).
# Pass beyond the common conditions (inventory §10, "Grant revoked once in
# effect, two ledger rows"): while cut off, both sites revoke one view grant;
# after heal the grant is revoked at both sites and each site's ledger holds
# both revocations.
#
# Driven by: SQL in the shape of the registry's RevokeGrant
# (ops/goat-zenoh-portal/internal/registry/grants.go) at schema version 5 and
# later, the write behind POST /api/access/grants/{id}/revoke: when the grant
# is not yet revoked in the ledger, a goat_revocations row (goat_revoke); the
# grants row itself is insert-only and never changed. Status is read from
# grants_effective. Before the cut A records the grant.

GRANT="grant-$(xid)"
# Two ledger rows with ids made at each site: nothing collides.
EXPECT=""

seed() {
  reg a "INSERT INTO grants (id, grantee_kind, grantee_id, producer, granted_by, effective_from, created_at)
         VALUES ('$GRANT', 'org', 'harness-org', 'harness-producer', 'partition-harness', $(now_s), $(now_s));"
}
revoke() { # revoke <site>
  if [[ "$(reg "$1" "SELECT goat_revoked('portal.grant', '$GRANT');")" != t ]]; then
    reg "$1" "SELECT goat_revoke('portal.grant', '$GRANT', 'site_$1');" > /dev/null
  fi
}
write_a() { revoke a; }
write_b() { sleep 1; revoke b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: status of $GRANT" "$(reg "$s" "SELECT status FROM grants_effective WHERE id = '$GRANT';")" revoked
    expect_eq "$s: ledger rows for $GRANT" "$(reg_ledger "$s" portal.grant "$GRANT")" 2
  done
}
