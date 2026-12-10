# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C39. Class 4: one admin invite's token accepted at both sites.
# Pass beyond the common conditions (inventory §10): an admin invite minted at
# A; while cut off, its token is accepted at A and at B; after heal the invite
# is used at both sites, the double use is in the resolution queue, and the
# token is refused at both sites.
#
# Driven by: the operator's web form POST /invites at A before the cut (op,
# ../admin-stores.sh), then the public POST /invites/{token}/accept at each
# site, which makes the invitee's identity at that site's Kratos. The invite
# is left unbound and each accept gives an address of its own, so the two
# identities do not collide in Kratos (that is row C41's scenario). The token
# stays in the scenario's scratch directory and is never printed.

TAG="c39-$RUN"
# Both sites update one row (used_at, used_by_email); B, which applies A's
# update after its own, keeps its own by last write.
EXPECT="b id_console_onboard resolution admin_invites update_update:keep_local 1"

seed() {
  # op runs curl in the proxy container, so the page is written here, from its output.
  op a POST /invites \
    --data-urlencode "csrf=$(op_csrf a)" --data-urlencode "preset_groups=data.view.notional" \
    --data-urlencode "ttl_hours=24" > "$SCRATCH/minted"
  sed -n 's#.*/invites/\([^/"?]*\)/accept.*#\1#p' "$SCRATCH/minted" | head -1 > "$SCRATCH/token"
  rm -f "$SCRATCH/minted"
  # The stored hash, made here, so the token itself never reaches a query.
  cdb a "SELECT id FROM admin_invites WHERE token_hash = '$(printf '%s' "$(cat "$SCRATCH/token")" | sha256sum | cut -c1-64)';" > "$SCRATCH/id"
}
accept() { # accept <site> <email>  -> the HTTP status of the public accept at that site
  local port="CONSOLE_PORT_$1"
  curl -sS -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${!port}/invites/$(cat "$SCRATCH/token")/accept" \
    --data-urlencode "name=$TAG" --data-urlencode "email=$2" || true
}
write_a() { accept a "$TAG-a@example.org" > "$SCRATCH/a"; }
write_b() { accept b "$TAG-b@example.org" > "$SCRATCH/b"; }

check() {
  local s id
  id="$(cat "$SCRATCH/id")"
  expect_eq "an admin invite id was minted" "$([[ "$id" == ainv-* ]] && echo yes || echo "no: $id")" yes
  expect_eq "a: accept while cut off" "$(cat "$SCRATCH/a")" 200
  expect_eq "b: accept while cut off" "$(cat "$SCRATCH/b")" 200
  for s in a b; do
    expect_eq "$s: the invite is used" "$(cdb "$s" "SELECT used_at IS NOT NULL FROM admin_invites WHERE id = '$id';")" t
    expect_eq "$s: the double use in the resolution queue" "$(queue_entries "$s" id_console_onboard admin_invites "$id")" 1
    expect_eq "$s: the token after heal" "$(accept "$s" "$TAG-again@example.org")" 400
  done
}
