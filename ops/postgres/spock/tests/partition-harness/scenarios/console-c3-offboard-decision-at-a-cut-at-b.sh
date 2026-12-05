# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C10. Class 3: the operator's offboard decision and the offboard cut
# (design §3.1: a revocation, which any site may make).
# Pass beyond the common conditions (inventory §10): a person admitted and
# minted at A before the cut; while cut off, an operator at A records the
# person offboarded, then an operator at B queues the cut and B's runner runs
# it. Both writes are accepted at their own site, and after heal the person is
# offboarded at both sites, with their setup key revoked and their identity
# inactive at both.
#
# Driven by: the real console and the real onboard-runner (../admin-stores.sh).
# At A, the machine route POST /api/onboard/proposals/{id}/offboard
# (MarkOffboardedFrom in ops/goat-id-console/internal/onboardstore/proposals.go),
# the decision that records an offboard. At B, the operator page
# POST /onboarding/{id}/offboard-cut through the trusted proxy
# (RequestOffboardDeparture, the write behind RequestOffboard), then one cycle
# of B's runner, which claims and runs the cut.

WHO="c3-offcut-$RUN"
# Both sites write the one proposal row. B's writes are the later ones, so B
# keeps its row when A's decision arrives, and A applies B's.
EXPECT="b id_console_onboard resolution onboard_proposals update_update:keep_local 1"

seed() {
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  runner_cycle a
}
write_a() {
  con_status a POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/offboard" \
    '{"note": "access cut at site A by the operator"}' > "$SCRATCH/resp-a"
}
write_b() {
  op b POST "/onboarding/$(cat "$SCRATCH/id")/offboard-cut" -o /dev/null -w '%{http_code} %{redirect_url}' \
    --data-urlencode "csrf=$(op_csrf b)" --data-urlencode "reason_class=left-service" \
    --data-urlencode "effective=$(date -u +%Y-%m-%d)" > "$SCRATCH/resp-b"
  runner_cycle b
}

check() {
  local s id
  id="$(cat "$SCRATCH/id")"
  echo "      [a] $(cat "$SCRATCH/resp-a")"
  echo "      [b] $(cat "$SCRATCH/resp-b")"
  grep -E 'msg=(offboard claimed|revoked)|level=ERROR' "$SCRATCH/runner-b.log" | sed 's/^/      [runner b] /' || true
  expect_eq "a: the offboard recorded" "$(cat "$SCRATCH/resp-a")" "200 -"
  expect_eq "b: the cut queued" "$(sed -n 's/.*[?&]flash=\([^&]*\).*/\1/p' "$SCRATCH/resp-b")" offboard_cut_queued
  expect_eq "runner b revoked $WHO" "$(grep -c 'msg=revoked' "$SCRATCH/runner-b.log")" 1
  expect_eq "runner b errors" "$(grep -c 'level=ERROR' "$SCRATCH/runner-b.log")" 0
  for s in a b; do
    expect_eq "$s: $WHO's proposal" "$(cdb "$s" "SELECT status FROM onboard_proposals WHERE id = '$id';")" offboarded
    expect_eq "$s: live setup keys named $WHO" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = '$WHO' AND NOT revoked;")" 0
    expect_eq "$s: active identities for $WHO" "$(kr "$s" "SELECT count(*) FROM identities WHERE traits->>'name' = '$WHO' AND state = 'active';")" 0
  done
}
