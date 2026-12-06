# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C40. Class 3: a revocation (design §3.1, ledger kind console.invite).
# Pass beyond the common conditions (inventory §10): an admin invite minted at
# A; while cut off, A revokes it and its token is accepted at B; after heal
# each site's ledger holds the revocation, the token is refused at both
# sites, and the identity B's accept made is one resolution-queue entry at
# both sites, for an admin to review (keep and queue).
#
# Driven by: the real console at each site (../admin-stores.sh). Before the
# cut, the operator mints through POST /invites at A (op, the admin web form,
# through the trusted proxy); its page carries the accept URL. While cut off,
# A revokes through POST /invites/{id}/revoke, the form the invite list posts,
# and B takes the public POST /invites/{token}/accept, which makes the
# invitee's identity at B's Kratos. The invite is bound to a per-run address,
# so the accept form needs no address and the id is found by it. The token
# stays in the scenario's scratch directory and is never printed.

EMAIL="c40-invite-$RUN@example.org"
# Both sites update one row (A revoked_at, B used_at); B, which applies A's
# update after its own, keeps its own by last write. The revocation holds from
# the ledger.
EXPECT="b id_console_onboard resolution admin_invites update_update:keep_local 1"

seed() {
  # op runs curl in the proxy container, so the page is written here, from its output.
  op a POST /invites \
    --data-urlencode "csrf=$(op_csrf a)" --data-urlencode "preset_groups=data.view.notional" \
    --data-urlencode "ttl_hours=24" --data-urlencode "email=$EMAIL" > "$SCRATCH/minted"
  sed -n 's#.*/invites/\([^/"?]*\)/accept.*#\1#p' "$SCRATCH/minted" | head -1 > "$SCRATCH/token"
  rm -f "$SCRATCH/minted"
  cdb a "SELECT id FROM admin_invites WHERE email = '$EMAIL';" > "$SCRATCH/id"
}
accept() { # accept <site>  -> the HTTP status of the public accept at that site
  local port="CONSOLE_PORT_$1"
  curl -sS -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${!port}/invites/$(cat "$SCRATCH/token")/accept" \
    --data-urlencode "name=c40 $RUN" || true
}
write_a() {
  op a POST "/invites/$(cat "$SCRATCH/id")/revoke" -o /dev/null -w '%{http_code}' \
    --data-urlencode "csrf=$(op_csrf a)" > "$SCRATCH/a"
}
write_b() { sleep 1; accept b > "$SCRATCH/b"; }

check() {
  local s id
  id="$(cat "$SCRATCH/id")"
  expect_eq "an admin invite id was minted" "$([[ "$id" == ainv-* ]] && echo yes || echo "no: $id")" yes
  expect_eq "a: revoke while cut off" "$(cat "$SCRATCH/a")" 303
  expect_eq "b: accept while cut off" "$(cat "$SCRATCH/b")" 200
  for s in a b; do
    expect_eq "$s: ledger rows for the invite" "$(con_ledger "$s" console.invite "$id")" 1
    expect_eq "$s: the token after heal" "$(accept "$s")" 400
    expect_eq "$s: the accept after the revoke in the resolution queue" "$(queue_entries "$s" id_console_onboard admin_invites "$id")" 1
  done
}
