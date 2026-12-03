# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C11. Class 3: an offboard (design §3.1: any site's runner may run it).
# Pass beyond the common conditions (inventory §10, "Both sites' runners
# finish; no error from the second"): a person admitted and minted at A, and
# their offboard requested at A, before the cut; while cut off, each site's
# runner runs one cycle; both runners revoke, neither logs an error, and after
# heal the person is offboarded at both sites, with their setup key revoked
# and their identity inactive at both.
#
# Driven by: the real console and the real onboard-runner (../admin-stores.sh).
# The cut is queued with SQL in the shape of the store's RequestOffboardDeparture
# (ops/goat-id-console/internal/onboardstore/proposals.go), the write behind the
# operator page's Offboard button, which has no machine route. The runner claims the offboard (POST /api/onboard/proposals/{id}/offboard-claim,
# ClaimOffboard), runs `goat admin onboard <handle> --revoke --native` (the
# harness's stand-in records it, and runner_cycle makes the revoke's writes at
# that site), and writes the result back.

WHO="c3-off-$RUN"
# Both runners revoke the one setup key and write the result to the one
# proposal row; B's, the later, is kept by last write. The claim itself is
# site-local in the design.
EXPECT="b id_console_onboard resolution onboard_proposals update_update:keep_local 1
b netbird resolution setup_keys update_update:keep_local 1"

uuid4() { # a random identity id: the approving admin's Kratos identity, as the session records it
  local h; h="$(openssl rand -hex 16)"
  echo "${h:0:8}-${h:8:4}-4${h:13:3}-8${h:17:3}-${h:20:12}"
}

seed() {
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  runner_cycle a
  cdb a "UPDATE onboard_proposals
           SET status = 'offboard-requested', offboard_requested_by = 'admin@example.org',
               offboard_requested_at = $(now_s), offboard_requested_by_identity = '$(uuid4)', offboard_operator_audit = '',
               offboard_reason_class = 'left-service', offboard_reason_text = '', offboard_effective = '$(date -u +%Y-%m-%d)'
         WHERE id = '$(cat "$SCRATCH/id")' AND status = 'onboarded';" > /dev/null
}
write_a() { runner_cycle a; }
write_b() { runner_cycle b; }

check() {
  local s
  for s in a b; do
    grep -E 'msg=(offboard claimed|revoked)|level=ERROR' "$SCRATCH/runner-$s.log" | sed "s/^/      [runner $s] /" || true
    expect_eq "runner $s revoked $WHO" "$(grep -c 'msg=revoked' "$SCRATCH/runner-$s.log")" 1
    expect_eq "runner $s errors" "$(grep -c 'level=ERROR' "$SCRATCH/runner-$s.log")" 0
    expect_eq "$s: $WHO's proposal" "$(cdb "$s" "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';")" offboarded
    expect_eq "$s: live setup keys named $WHO" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = '$WHO' AND NOT revoked;")" 0
    expect_eq "$s: active identities for $WHO" "$(kr "$s" "SELECT count(*) FROM identities WHERE traits->>'name' = '$WHO' AND state = 'active';")" 0
  done
}
