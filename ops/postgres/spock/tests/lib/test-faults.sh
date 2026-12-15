#!/usr/bin/env bash
# Tests faults.sh, the fault classes the nightly chaos run injects into the
# two Spock sites of two-site.sh (ADR 1322).
#
# Part 1 needs no Docker: an unknown fault class, a number that is not a
# whole number, and a site other than a or b are refused before anything is
# changed; the skew arguments carry the preload and a signed offset.
# Part 2 needs Linux Docker, passwordless sudo, tc, nsenter and IMAGE (CI
# passes the postgres-spock image): two sites, one replicated table, both
# subscriptions as two-site.sh creates them, site B on the skew image.
#   - skew: B's database clock is FAULT_SKEW_SECONDS off A's;
#   - loss: netem is on each site, a connection from A to B is slowed by it,
#     the other site is still reached (a row crosses both ways), and the time
#     of the harness's own queries over a published port is printed;
#     removed, no netem is left;
#   - kill: B killed with SIGKILL comes back, keeps its committed rows,
#     and a row written at A while it was down reaches it;
#   - oneway: with A's connections to B dropped, A's row reaches B and B's
#     row does not reach A; removed, B's row reaches A and no rule is left.
# Without IMAGE, Docker or sudo, part 2 is reported as skipped.
#
# Usage: bash ops/postgres/spock/tests/lib/test-faults.sh
#        IMAGE=postgres-spock:smoke bash ops/postgres/spock/tests/lib/test-faults.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

fails=0
ok()   { echo "  ok    $1"; }
fail() { echo "  FAIL  $1"; fails=$((fails + 1)); }

PFX="${FAULT_TEST_PFX:-faults-test-$$}"
# shellcheck disable=SC2034  # NET and PW are read by the sourced two-site.sh
NET="$PFX-net" PW="faults-test"
# shellcheck source=faults.sh
source "$HERE/faults.sh"

echo "== part 1: bad input is refused before anything changes"
calls=0
docker() { calls=$((calls + 1)); }
sudo() { calls=$((calls + 1)); }
for c in none loss skew kill oneway; do
  if fault_valid "$c"; then ok "class '$c' is accepted"; else fail "class '$c' refused"; fi
done
rc=0; fault_valid partition 2>/dev/null || rc=$?
if [[ $rc -eq 2 ]]; then ok "class 'partition' is refused (exit 2)"; else fail "class 'partition': exit $rc"; fi
rc=0; FAULT_LOSS_PCT=10% fault_loss_on 2>/dev/null || rc=$?
if [[ $rc -eq 2 && $calls -eq 0 ]]; then ok "loss '10%' is refused (exit 2), nothing run"; else fail "loss '10%': exit $rc, $calls call(s)"; fi
rc=0; FAULT_SKEW_SECONDS=2m fault_skew_run_args >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 2 ]]; then ok "skew '2m' is refused (exit 2)"; else fail "skew '2m': exit $rc"; fi
rc=0; fault_kill c 2>/dev/null || rc=$?
if [[ $rc -eq 2 && $calls -eq 0 ]]; then ok "kill at site 'c' is refused (exit 2), nothing run"; else fail "kill at 'c': exit $rc, $calls call(s)"; fi
got="$(FAULT_SKEW_SECONDS=-120 fault_skew_run_args | paste -sd' ' -)"
want="-e LD_PRELOAD=/usr/lib64/libfaketime.so.1 -e FAKETIME=-120 -e FAKETIME_DONT_FAKE_MONOTONIC=1"
if [[ "$got" == "$want" ]]; then ok "skew -120: $got"; else fail "skew -120: got '$got'"; fi
got="$(FAULT_SKEW_SECONDS=90 fault_skew_run_args | sed -n 4p)"
if [[ "$got" == FAKETIME=+90 ]]; then ok "skew 90 is given to libfaketime as +90"; else fail "skew 90: got '$got'"; fi
unset -f docker sudo

# shellcheck source=two-site.sh
source "$HERE/two-site.sh"

echo "== part 2: real Docker, each fault takes effect and the sites still replicate"
if [[ -z "${IMAGE:-}" ]] || ! docker info >/dev/null 2>&1 || [[ "$(uname -s)" != Linux ]] \
   || ! sudo -n true 2>/dev/null || ! command -v tc >/dev/null || ! command -v nsenter >/dev/null \
   || ! command -v iptables >/dev/null; then
  echo "  skip  part 2 needs Linux Docker, passwordless sudo, tc, nsenter, iptables and IMAGE"
else
  trap ts_down EXIT
  # shellcheck disable=SC2034  # TS_PORT_a, TS_PORT_b and TS_IMAGE_b are read by ts_up
  TS_PORT_a="${FAULT_TEST_PORT_A:-25532}" TS_PORT_b="${FAULT_TEST_PORT_B:-25533}" TS_IMAGE_b="$IMAGE-faketime"
  fault_skew_image "$IMAGE" "$TS_IMAGE_b"
  ts_site_run_args() { [[ "$1" != b ]] || fault_skew_run_args; }
  ts_up
  for s in a b; do
    q "$s" postgres "CREATE EXTENSION IF NOT EXISTS spock;"
    q "$s" postgres "CREATE TABLE ft (id int PRIMARY KEY, site text);"
  done
  ts_node_create postgres
  for s in a b; do q "$s" postgres "SELECT spock.repset_add_table('default', 'ft');" >/dev/null; done
  ts_sub_create postgres default
  ts_wait_replicating postgres

  arrives() { # arrives <site> <id> <limit>  -> seconds until row <id> is at <site>, or "late"
    local i
    for ((i = 0; i <= $3; i++)); do
      [[ "$(q "$1" postgres "SELECT count(*) FROM ft WHERE id = $2;")" == 1 ]] && { echo "$i"; return; }
      sleep 1
    done
    echo late
  }

  if fault_skew_verify; then ok "skew: B's database clock is ${FAULT_SKEW_SECONDS}s off A's"; else fail "skew not in effect"; fi

  # Milliseconds for five connections from A's container to B's database.
  a_to_b_ms() {
    docker exec -e PGPASSWORD="$PW" "$PFX-a" bash -c \
      "s=\$(date +%s%N); for i in 1 2 3 4 5; do psql -h $PFX-b -U replicator -d postgres -tAc 'SELECT 1' >/dev/null; done; echo \$(( (\$(date +%s%N) - s) / 1000000 ))"
  }
  clean_ms="$(a_to_b_ms)"
  fault_loss_on
  lossy_ms="$(a_to_b_ms)"
  # Each connection takes several round trips, each at least 2 x 30 ms (50 ms - 20 ms jitter, both ways).
  if (( lossy_ms - clean_ms >= 5 * 60 )); then ok "loss: A to B is slowed (${clean_ms} ms clean, ${lossy_ms} ms with netem, five connections)"
  else fail "loss: A to B not slowed (${clean_ms} ms clean, ${lossy_ms} ms with netem)"; fi
  if [[ -n "$(fault_loss_shown a)" && -n "$(fault_loss_shown b)" ]]; then ok "loss: netem on both sites: $(fault_loss_shown a | sed 's/.*netem/netem/')"; else fail "loss: netem missing"; fi
  q a postgres "INSERT INTO ft VALUES (1, 'a');"
  q b postgres "INSERT INTO ft VALUES (2, 'b');"
  t1="$(arrives b 1 30)"; t2="$(arrives a 2 30)"
  if [[ "$t1" != late && "$t2" != late ]]; then ok "loss: rows cross both ways (${t1}s, ${t2}s)"; else fail "loss: a->b $t1, b->a $t2"; fi
  # The harness's own connection to a site (a published port) is not filtered.
  t0=$(date +%s%N); for _ in 1 2 3 4 5 6 7 8 9 10; do q a postgres "SELECT 1;" >/dev/null; done; ms=$(( ($(date +%s%N) - t0) / 1000000 ))
  echo "        ten queries to A over its published port took ${ms} ms"
  fault_loss_off
  if [[ -z "$(fault_loss_shown a)$(fault_loss_shown b)" ]]; then ok "loss removed: no netem left"; else fail "loss: netem left after fault_loss_off"; fi

  ts_cut postgres
  fault_kill b
  if [[ "$(q b postgres "SELECT count(*) FROM ft WHERE id IN (1, 2);")" == 2 ]]; then ok "kill: B's committed rows survive"; else fail "kill: B lost rows"; fi
  q a postgres "INSERT INTO ft VALUES (3, 'a');"
  ts_heal postgres
  ts_wait_replicating postgres
  t="$(arrives b 3 60)"
  if [[ "$t" != late ]]; then ok "kill: A's row written while B was down reaches B after the heal (${t}s)"; else fail "kill: row 3 never reached B"; fi
  if fault_skew_verify >/dev/null; then ok "kill: B restarted keeps its skew"; else fail "kill: B lost its skew on restart"; fi

  fault_oneway_on
  if [[ "$(fault_oneway_shown | wc -l)" -eq 2 ]]; then ok "oneway: both rules are in A's namespace: $(fault_oneway_shown | paste -sd';' -)"; else fail "oneway: want 2 rules in A's namespace, got: $(fault_oneway_shown | paste -sd';' -)"; fi
  q a postgres "INSERT INTO ft VALUES (4, 'a');"
  q b postgres "INSERT INTO ft VALUES (5, 'b');"
  t="$(arrives b 4 30)"
  if [[ "$t" != late ]]; then ok "oneway: A's row reaches B (${t}s)"; else fail "oneway: A's row 4 never reached B"; fi
  t="$(arrives a 5 20)"
  if [[ "$t" == late ]]; then ok "oneway: B's row does not reach A in 20 s"; else fail "oneway: B's row 5 reached A (${t}s) through the drop"; fi
  fault_oneway_off
  if left="$(fault_oneway_shown)" && [[ -z "$left" ]]; then ok "oneway removed: no rule left"; else fail "oneway: rule left after fault_oneway_off, or the listing failed: $left"; fi
  t="$(arrives a 5 300)"
  if [[ "$t" != late ]]; then ok "oneway: B's row reaches A after the drop is removed (${t}s)"; else fail "oneway: B's row 5 never reached A after the drop was removed"; fi
fi

if [[ $fails -gt 0 ]]; then
  echo "test-faults: $fails failure(s)"
  exit 1
fi
echo "test-faults: ok"
