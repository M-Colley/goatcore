# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C27. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "One secret issued"):
# while cut off, B's console refuses to approve an operator-key request A owns,
# before anything is minted, and A's approval is accepted; after heal both
# sites hold the one key A issued (one fingerprint) and A's key directory holds
# its file.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh).
# Before the cut, A admits the person (the key is filed under a roster handle)
# and the runner's principal files the request with
# POST /api/onboard/operator-keys, so both sites hold it, owned by A. The
# decisions are POST /api/onboard/operator-keys/{id}/approve by a second
# operator principal, as the two-person rule requires. With a site configured
# the store refuses a site that does not own the request (inventory C27),
# answering 409 with the code not_owner.

WHO="c27-opkey-$RUN"
EXPECT=""

seed() {
  con_admit a "$WHO" "$WHO@example.org" > /dev/null
  con_opkey_request a "$WHO" > "$SCRATCH/request"
  awk '{print $3}' "$SCRATCH/request" > "$SCRATCH/id"
}
write_a() { con_decide a "$(cat "$SCRATCH/id")" approve > "$SCRATCH/a"; }
write_b() { con_decide b "$(cat "$SCRATCH/id")" approve > "$SCRATCH/b"; }

check() {
  local s id fp; id="$(cat "$SCRATCH/id")"
  expect_eq "a: request filed before the cut" "$(awk '{print $1, $2}' "$SCRATCH/request")" "200 -"
  expect_eq "a: approval at the owner site" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: approval off the owner site" "$(cat "$SCRATCH/b")" "409 not_owner"
  fp="$(cdb a "SELECT fingerprint FROM operator_keys WHERE id = '$id';")"
  expect_eq "a: a fingerprint was issued" "$([[ -n "$fp" ]] && echo yes || echo no)" yes
  for s in a b; do
    expect_eq "$s: $WHO's key after heal" \
      "$(cdb "$s" "SELECT status || ' ' || owner_site || ' ' || fingerprint FROM operator_keys WHERE id = '$id';")" "active site_a $fp"
  done
  expect_eq "a: $WHO's key file" "$([[ "$(opkey_file a "$WHO")" != absent ]] && echo present || echo absent)" present
}
