# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C28. Class 3: a revocation (design §3.1, ledger kind console.operator_key).
# Pass beyond the common conditions (inventory §10, "Key revoked; key directory
# without it at both sites"): a key issued at A before the cut; while cut off
# both sites revoke it; after heal it is revoked at both sites, each site's
# ledger holds the revocation, and neither site's key directory holds its file.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh).
# Before the cut, A admits the person, the runner's principal files the request
# and a second operator principal approves it at A
# (POST /api/onboard/operator-keys, /{id}/approve), so A's key directory holds
# the file. The revocations are POST /api/onboard/operator-keys/{id}/revoke at
# each site; a revocation is not owner-filtered (onboardstore/owner.go).

WHO="c28-opkey-$RUN"
# Both sites update one row; B's, the later, is kept by last write. Each site
# also writes the key's ledger row under the id derived from the kind and the
# key (onboardstore/ledger.go), so the second insert of that id is an
# insert_exists resolution at each site, the later write kept at both.
EXPECT="b id_console_onboard resolution operator_keys update_update:keep_local 1
a id_console_onboard resolution goat_revocations insert_exists:apply_remote 1
b id_console_onboard resolution goat_revocations insert_exists:keep_local 1"

seed() {
  local id
  con_admit a "$WHO" "$WHO@example.org" > /dev/null
  id="$(con_opkey_request a "$WHO" | awk '{print $3}')"
  echo "$id" > "$SCRATCH/id"
  con_decide a "$id" approve > "$SCRATCH/approve"
}
write_a() { con_decide a "$(cat "$SCRATCH/id")" revoke > "$SCRATCH/a"; }
write_b() { sleep 1; con_decide b "$(cat "$SCRATCH/id")" revoke > "$SCRATCH/b"; }

check() {
  local s id; id="$(cat "$SCRATCH/id")"
  expect_eq "a: approval before the cut" "$(cat "$SCRATCH/approve")" "200 -"
  expect_eq "a: revoke while cut off" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: revoke while cut off" "$(cat "$SCRATCH/b")" "200 -"
  for s in a b; do
    expect_eq "$s: status of $WHO's key" "$(cdb "$s" "SELECT status FROM operator_keys WHERE id = '$id';")" revoked
    expect_eq "$s: ledger rows for the key" "$(con_ledger "$s" console.operator_key "$id")" 1
    expect_eq "$s: $WHO's key file" "$(opkey_file "$s" "$WHO")" absent
  done
}
