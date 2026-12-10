# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C29. Class 5: global derived state (the operator-key directory).
# Pass beyond the common conditions (inventory §10, "Each site reconciles what
# it holds"): while cut off, A, the owner and the hub, approves a key; after
# heal the key is active at both sites, the key file stays at the approving
# site, and B's reconcile reports the key as recorded but not granted there.
# The file holds the key's secret, which stays at the site that issued it
# (design §3.2), so B writes no copy of it.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh).
# Before the cut, A admits the person and the runner's principal files the
# request; while cut off a second operator principal approves it at A
# (POST /api/onboard/operator-keys/{id}/approve), which writes A's key
# directory (opkeys.Dir.Write). Each site's directory is that site's
# OPERATOR_KEY_DIR, read by its portal in a deployment.

WHO="c29-opkey-$RUN"
EXPECT=""

seed() {
  con_admit a "$WHO" "$WHO@example.org" > /dev/null
  con_opkey_request a "$WHO" | awk '{print $3}' > "$SCRATCH/id"
}
write_a() { con_decide a "$(cat "$SCRATCH/id")" approve > "$SCRATCH/a"; }

check() {
  local s
  expect_eq "a: approval while cut off" "$(cat "$SCRATCH/a")" "200 -"
  for s in a b; do
    expect_eq "$s: status of $WHO's key" "$(cdb "$s" "SELECT status FROM operator_keys WHERE id = '$(cat "$SCRATCH/id")';")" active
  done
  expect_eq "a: $WHO's key file" "$([[ "$(opkey_file a "$WHO")" != absent ]] && echo present || echo absent)" present
  expect_eq "b: $WHO's key file" "$(opkey_file b "$WHO")" absent
  expect_eq "b: reconcile" "$(CON_TOKEN="$CONSOLE_DECIDER_TOKEN" con_status b POST /api/onboard/operator-keys/reconcile '{}')" "200 -"
  expect_eq "b: reconcile reports $WHO's key recorded but not granted at B" \
    "$(jq -r --arg h "$WHO" 'any(.recorded_but_not_granted[]; . == $h)' "$SCRATCH/con_status.body")" true
}
