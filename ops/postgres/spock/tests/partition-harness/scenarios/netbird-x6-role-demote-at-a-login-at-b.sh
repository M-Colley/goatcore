# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N6. Rule X6: a privilege removed by editing a row that other writes also
# rewrite. Removing a privilege is a revocation (class 3): ledger kind
# netbird.user.role, captured from the demotion, with a guard that refuses a
# later write putting the role back without a reinstate (an extension of
# ADR 1193).
#
# Driven by: SQL, in the shape of NetBird's own writes.
#   A, cut off: `goat admin platform-admin revoke` (platform_admin.rs
#     step_nb_role) -> `PUT /api/users/{id}` role=user, which NetBird saves as
#     `UPDATE users SET role = ...`.
#   B, cut off, a second later: the user logs in at B. SaveUserLastLogin
#     (store/sql_store.go) reads the row and saves all of it, so B's commit
#     carries the role B still holds, admin.
# Pass beyond the common conditions: the role stays user at both sites after
# heal, and B's last_login is kept.

U=$(xid)
EXPECT="
b netbird resolution users update_update:keep_local 1
"

seed() {
  nb a "INSERT INTO users (id, account_id, role, is_service_user, non_deletable, auto_groups, blocked,
                           pending_approval, created_at, issued)
        VALUES ('$U', '$ACCT', 'admin', false, false, '[]', false, false, now(), 'jwt');"
}
write_a() { nb a "UPDATE users SET role = 'user' WHERE id = '$U';"; }
write_b() {
  sleep 1
  nb b "UPDATE users SET role = u.role, auto_groups = u.auto_groups, blocked = u.blocked,
                         pending_approval = u.pending_approval, last_login = now()
          FROM (SELECT role, auto_groups, blocked, pending_approval FROM users WHERE id = '$U') u
         WHERE users.id = '$U';"
}

check() {
  for s in a b; do
    expect_eq "$s: role stays demoted" "$(nb "$s" "SELECT role FROM users WHERE id='$U';")" user
    expect_eq "$s: B's login kept"     "$(nb "$s" "SELECT (last_login IS NOT NULL)::text FROM users WHERE id='$U';")" true
  done
}
