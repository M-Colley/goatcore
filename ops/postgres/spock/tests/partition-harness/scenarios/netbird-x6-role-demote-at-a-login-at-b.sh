# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N6. Rule X6: a privilege removed by editing a row that other writes also
# rewrite. Removing a privilege is a revocation (class 3): ledger kind
# netbird.user.role, captured from the demotion, with a guard that caps every
# later write of the row, and an explicit reinstatement as the only re-grant
# (an extension of ADR 1193).
#
# Driven by: SQL, in the shape of NetBird's own writes.
#   A, cut off: `goat admin platform-admin revoke` (platform_admin.rs
#     step_nb_role) -> `PUT /api/users/{id}` role=user, which NetBird saves as
#     `UPDATE users SET role = ...`.
#   B, cut off, a second later: the user logs in at B. SaveUserLastLogin
#     (store/sql_store.go) reads the row and saves all of it, so B's commit
#     carries the role B still holds, admin.
#   B, after heal: a dashboard page loaded before the demotion saves the user
#     (`PUT /api/users/{id}` carries the role it shows, admin).
#   A, after heal: the hub grants the role again: goat_reinstate_netbird_role,
#     then `PUT /api/users/{id}` role=admin.
# Pass beyond the common conditions: after heal the role is user at both
# sites, B's last_login kept and one revoke event in the ledger at each; B's
# stale save leaves it user; after the hub's reinstatement and grant the role
# is admin at both, with one reinstate event at each.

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

ledger() { nb "$1" "SELECT count(*) FROM goat_revocations WHERE kind='netbird.user.role' AND subject_id='$U' AND action='$2';"; }
after_heal() {
  for s in a b; do
    expect_eq "$s: role stays demoted" "$(nb "$s" "SELECT role FROM users WHERE id='$U';")" user
    expect_eq "$s: B's login kept"     "$(nb "$s" "SELECT (last_login IS NOT NULL)::text FROM users WHERE id='$U';")" true
    expect_eq "$s: revoke events in the ledger" "$(ledger "$s" revoke)" 1
  done
  nb b "UPDATE users SET role = 'admin' WHERE id = '$U';"
  sync_all
  for s in a b; do
    expect_eq "$s: a stale save does not re-grant" "$(nb "$s" "SELECT role FROM users WHERE id='$U';")" user
  done
  nb a "SELECT goat_reinstate_netbird_role('$U', 'hub-operator'); UPDATE users SET role = 'admin' WHERE id = '$U';" >/dev/null
}

check() {
  for s in a b; do
    expect_eq "$s: role granted again by the hub" "$(nb "$s" "SELECT role FROM users WHERE id='$U';")" admin
    expect_eq "$s: reinstate events in the ledger" "$(ledger "$s" reinstate)" 1
  done
}
