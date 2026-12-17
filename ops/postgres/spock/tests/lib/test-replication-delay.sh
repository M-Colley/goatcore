#!/usr/bin/env bash
# Tests replication-delay.sh: a delay injected between the two Spock sites of
# two-site.sh holds each site's changes back from the other for that long,
# both ways, and clearing it restores prompt replication (gate row I6).
#
# Part 1 needs no Docker: a delay that is not a whole number of seconds, or
# with no database named, is refused before anything is changed; and a settle
# wait that times out names the site and the database; in quiet mode (a
# cleanup's) it still settles every other site and database.
# Part 2 needs Linux Docker and IMAGE (CI passes the postgres-spock image it
# builds): two sites, one replicated table, both subscriptions as two-site.sh
# creates them. With no delay a row crosses at once. With a delay of
# RD_SECS seconds:
#   - the delay is the one each site's subscription holds;
#   - a row written at either site is not at the other half-way through the
#     delay, and is there after it;
#   - the same key written at both sites inside the window is accepted at
#     each, since neither has seen the other's (the case a write path is
#     measured for).
# Cleared, a row crosses at once again; cleared while a change is still held,
# it is applied once, with no exception. A settle that cannot finish (one
# subscription off) names the site and the database and hands them to the
# caller's sync_diag within RD_SETTLE_MARGIN, and settles once it is back on.
# A site whose WAL ends on a page boundary settles like any other.
# Without IMAGE or Docker, part 2 is reported as skipped.
#
# Usage: ops/postgres/spock/tests/lib/test-replication-delay.sh
#        IMAGE=postgres-spock:smoke ops/postgres/spock/tests/lib/test-replication-delay.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

fails=0
ok()   { echo "  ok    $1"; }
fail() { echo "  FAIL  $1"; fails=$((fails + 1)); }

PFX="${RD_TEST_PFX:-replication-delay-test-$$}"
# shellcheck disable=SC2034  # NET and PW are read by the sourced two-site.sh
NET="$PFX-net" PW="delay-test"
# shellcheck source=two-site.sh
source "$HERE/two-site.sh"
# shellcheck source=replication-delay.sh
source "$HERE/replication-delay.sh"

echo "== part 1: a bad delay is refused before anything changes"
calls=0
q() { calls=$((calls + 1)); }
rc=0; rd_delay 2s postgres 2>/dev/null || rc=$?
if [[ $rc -eq 2 && $calls -eq 0 ]]; then ok "'2s' is refused (exit 2), no SQL run"; else fail "'2s': exit $rc, $calls SQL call(s)"; fi
rc=0; rd_delay 5 2>/dev/null || rc=$?
if [[ $rc -eq 2 && $calls -eq 0 ]]; then ok "no database named is refused (exit 2), no SQL run"; else fail "no database: exit $rc, $calls SQL call(s)"; fi
rc=0; rd_sub c 2>/dev/null || rc=$?
if [[ $rc -eq 2 ]]; then ok "a site other than a or b is refused"; else fail "site c: exit $rc"; fi
# A settle wait that times out at b: rd_settle names b and the database with
# the limit it set (the delay + RD_SETTLE_MARGIN, 90 unless set), hands them
# to the caller's sync_diag, or prints the line itself when there is none.
q() {
  case "$3" in
    *sub_apply_delay*) echo 15 ;;
    *wait_slot_confirm_lsn*) [[ "$1" == a ]] || { echo "ERROR:  canceling statement due to statement timeout" >&2; return 1; } ;;
  esac
}
want="rd_settle: the wait for site b's slots to confirm in database kratos did not finish in 22s (the 15s delay + 7s)"
sync_diag() { echo "sync_diag $1 $2 | $3"; }
rc=0; out="$(RD_SETTLE_MARGIN=7 rd_settle kratos 2>&1)" || rc=$?
if [[ $rc -eq 1 && "$out" == *"sync_diag b kratos | $want"* ]]; then ok "a settle timeout at b names b and kratos to sync_diag (exit 1)"; else fail "settle timeout with sync_diag: exit $rc, output: $out"; fi
unset -f sync_diag
rc=0; out="$(RD_SETTLE_MARGIN=7 rd_settle kratos 2>&1)" || rc=$?
if [[ $rc -eq 1 && "$out" == *"::error::$want"* ]]; then ok "without sync_diag the timeout line is printed itself (exit 1)"; else fail "settle timeout without sync_diag: exit $rc, output: $out"; fi
rc=0; out="$(rd_settle kratos 2>&1)" || rc=$?
if [[ $rc -eq 1 && "$out" == *"did not finish in 105s (the 15s delay + 90s)"* ]]; then ok "the margin is 90s unless RD_SETTLE_MARGIN is set"; else fail "default margin: exit $rc, output: $out"; fi
# A cleanup settles in quiet mode: a wait that times out at the first site
# (a) is not reported and does not stop the rest, so b and every later
# database are still settled, rd_clear still clears the delay, and the
# settle returns 1. Without quiet mode the first timeout stops it.
waits=""; diags=0
q() {
  case "$3" in
    *sub_apply_delay\ =*) waits+=" clear:$1/$2" ;;
    *sub_apply_delay*) echo 15 ;;
    *wait_slot_confirm_lsn*) waits+=" $1/$2"; [[ "$1" != a ]] || { echo "ERROR:  canceling statement due to statement timeout" >&2; return 1; } ;;
  esac
}
sync_diag() { diags=$((diags + 1)); }
ts_wait_replicating() { :; }
rc=0; RD_SETTLE_QUIET=1 rd_settle kratos postgres 2>/dev/null || rc=$?
if [[ $rc -eq 1 && "$waits" == " a/kratos b/kratos a/postgres b/postgres" && $diags -eq 0 ]]; then
  ok "quiet: a timed-out first site still settles the second and every database, unreported (exit 1)"
else
  fail "quiet settle: exit $rc, waits:$waits, sync_diag calls $diags"
fi
waits=""
RD_SETTLE_QUIET=1 rd_clear kratos 2>/dev/null || true
if [[ "$waits" == " a/kratos b/kratos clear:a/kratos clear:b/kratos" && $diags -eq 0 ]]; then
  ok "quiet rd_clear, as the harness cleanup calls it: settles both sites, then clears the delay"
else
  fail "quiet rd_clear: calls:$waits, sync_diag calls $diags"
fi
waits=""; diags=0; rc=0
rd_settle kratos postgres 2>/dev/null || rc=$?
if [[ $rc -eq 1 && "$waits" == " a/kratos" && $diags -eq 1 ]]; then
  ok "not quiet: the first timeout stops the settle and is reported"
else
  fail "settle not quiet: exit $rc, waits:$waits, sync_diag calls $diags"
fi
unset -f sync_diag
# shellcheck source=two-site.sh
source "$HERE/two-site.sh"

echo "== part 2: real Docker, a delay holds each site's changes back"
if [[ -z "${IMAGE:-}" ]] || ! docker info >/dev/null 2>&1 || [[ "$(uname -s)" != Linux ]]; then
  echo "  skip  part 2 needs Linux Docker and IMAGE"
else
  SECS="${RD_SECS:-8}"
  trap ts_down EXIT
  ts_up
  for s in a b; do
    q "$s" postgres "CREATE EXTENSION IF NOT EXISTS spock;"
    q "$s" postgres "CREATE TABLE rd_t (id int PRIMARY KEY, site text);"
  done
  ts_node_create postgres
  for s in a b; do q "$s" postgres "SELECT spock.repset_add_table('default', 'rd_t');" >/dev/null; done
  ts_sub_create postgres default
  ts_wait_replicating postgres

  # Seconds until row <id> is at <site>, polling once a second up to <limit>;
  # "late" when it does not arrive.
  arrives() { # arrives <site> <id> <limit>
    local i
    for ((i = 0; i <= $3; i++)); do
      [[ "$(q "$1" postgres "SELECT count(*) FROM rd_t WHERE id = $2;")" == 1 ]] && { echo "$i"; return; }
      sleep 1
    done
    echo late
  }

  q a postgres "INSERT INTO rd_t VALUES (1, 'a');"
  t="$(arrives b 1 5)"
  if [[ "$t" != late ]]; then ok "no delay: a's row at b after ${t}s"; else fail "no delay: a's row not at b within 5s"; fi

  rd_delay "$SECS" postgres
  if [[ "$(rd_get a postgres) $(rd_get b postgres)" == "$SECS $SECS" ]]; then ok "each site's subscription holds a ${SECS}s delay"; else fail "delays held: $(rd_get a postgres) $(rd_get b postgres), want $SECS $SECS"; fi

  half=$((SECS / 2))
  for pair in "a b 2" "b a 3"; do
    read -r from to id <<<"$pair"
    q "$from" postgres "INSERT INTO rd_t VALUES ($id, '$from');"
    sleep "$half"
    early="$(q "$to" postgres "SELECT count(*) FROM rd_t WHERE id = $id;")"
    t="$(arrives "$to" "$id" $((SECS + 10)))"
    if [[ "$early" == 0 && "$t" != late ]]; then
      ok "$from's row not at $to after ${half}s, there $((half + t))s after the write"
    else
      fail "$from to $to: at $to after ${half}s: $early row(s); arrived: $t"
    fi
  done

  # Both sites level, the delay still on: a settle writes nothing the delay
  # would hold back, so several together take less than one delay.
  t0=$(date +%s); rc=0
  for _ in 1 2 3; do rd_settle postgres || rc=$?; done
  t=$(( $(date +%s) - t0 ))
  if (( rc == 0 && t < SECS )); then ok "three settles of level sites inside the delay: ${t}s"; else fail "three settles of level sites: ${t}s of a ${SECS}s delay, exit $rc"; fi

  # The same key at both sites inside the window: each site accepts its own.
  q a postgres "INSERT INTO rd_t VALUES (10, 'a');"
  if q b postgres "INSERT INTO rd_t VALUES (10, 'b');" 2>/dev/null; then
    ok "the same key written at both sites inside the delay is accepted at each"
  else
    fail "b refused key 10: a's write reached b inside the delay"
  fi

  rd_clear postgres
  if [[ "$(rd_get a postgres) $(rd_get b postgres)" == "0 0" ]]; then ok "cleared: no delay held"; else fail "after clear: $(rd_get a postgres) $(rd_get b postgres)"; fi
  q b postgres "INSERT INTO rd_t VALUES (20, 'b');"
  t="$(arrives a 20 5)"
  if [[ "$t" != late ]]; then ok "cleared: b's row at a after ${t}s"; else fail "cleared: b's row not at a within 5s"; fi

  # Cleared while a change is still held back: the clear waits for it to be
  # applied before it restarts the worker, so nothing is applied twice (a
  # replayed transaction is discarded as a duplicate, an exception_log row).
  before="$(q b postgres "SELECT count(*) FROM spock.exception_log;")"
  rd_delay "$SECS" postgres
  q a postgres "INSERT INTO rd_t VALUES (30, 'a');"
  rd_clear postgres
  after="$(q b postgres "SELECT count(*) FROM spock.exception_log;")"
  if [[ "$(q b postgres "SELECT count(*) FROM rd_t WHERE id = 30;")" == 1 && "$after" == "$before" ]]; then
    ok "cleared with a change still held: applied once, no exception at b"
  else
    fail "cleared with a change still held: row 30 at b: $(q b postgres "SELECT count(*) FROM rd_t WHERE id = 30;"), exception_log rows $before -> $after"
  fi

  # The position a settle waits for, on fixed insert positions: past a page's
  # header, past a segment's first page's header, and after a record.
  while read -r pos want; do
    got="$(q a postgres "$(ts_record_end_sql "'$pos'::pg_lsn");")"
    if [[ "$got" == "$want" ]]; then ok "insert position $pos: the last record ends at $want"; else fail "insert position $pos: got '$got', want $want"; fi
  done <<'EOF'
0/4E90018 0/4E90000
0/5000028 0/5000000
0/4E90028 0/4E90028
EOF

  # A site whose WAL ends exactly on a page boundary, with nothing more being
  # written, still settles (#2807). pg_switch_wal leaves the WAL there: the
  # insert position is then past the next page's header, ahead of the write
  # position. Any later write moves the WAL off the boundary and would end a
  # stuck wait, so the background writer, which logs a snapshot every 15 s, is
  # paused, and the switch is repeated until the WAL has stayed there for 3 s
  # (an apply worker's progress row or an auto-analyze can still come first).
  for s in a b; do
    bgw="$(q "$s" postgres "SELECT pid FROM pg_stat_activity WHERE backend_type = 'background writer';")"
    docker exec "$PFX-$s" bash -c "kill -STOP $bgw"
    for _ in $(seq 1 20); do
      q "$s" postgres "SELECT pg_switch_wal();" >/dev/null
      sleep 3
      at="$(q "$s" postgres "SELECT pg_current_wal_insert_lsn() > pg_current_wal_lsn();")"
      [[ "$at" == t ]] && break
    done
    rc=0; RD_SETTLE_MARGIN=10 rd_settle postgres || rc=$?
    docker exec "$PFX-$s" bash -c "kill -CONT $bgw"
    if [[ "$at" == t && $rc -eq 0 ]]; then
      ok "$s's WAL on a page boundary: the settle finishes"
    else
      fail "$s's WAL on a page boundary (stayed there before the settle: $at): settle exit $rc"
    fi
  done

  # A settle that cannot finish: a's subscription off, so b's slot never
  # confirms b's newest change. rd_settle stops at the margin, names b and
  # the database to sync_diag, and settles once the subscription is back on.
  q a postgres "SELECT spock.sub_disable('sub_b_to_a', immediate := true);" >/dev/null
  q b postgres "INSERT INTO rd_t VALUES (40, 'b');"
  diag_args=""
  sync_diag() { diag_args="$1 $2"; echo "$3" >&2; }
  errf="$(mktemp)"
  t0=$SECONDS; rc=0
  RD_SETTLE_MARGIN=3 rd_settle postgres 2> "$errf" || rc=$?
  took=$((SECONDS - t0))
  if [[ $rc -eq 1 && "$diag_args" == "b postgres" && $took -le 20 ]] \
      && grep -qF "the wait for site b's slots to confirm in database postgres did not finish in 3s" "$errf" \
      && grep -qF "statement timeout" "$errf"; then
    ok "a settle that cannot finish stops after ${took}s, naming site b and database postgres to sync_diag"
  else
    fail "settle that cannot finish: exit $rc after ${took}s, sync_diag got '$diag_args', stderr: $(tr '\n' ' ' < "$errf")"
  fi
  rm -f "$errf"
  unset -f sync_diag
  q a postgres "SELECT spock.sub_enable('sub_b_to_a', immediate := true);" >/dev/null
  ts_wait_replicating postgres
  rc=0; rd_settle postgres || rc=$?
  if [[ $rc -eq 0 && "$(q a postgres "SELECT count(*) FROM rd_t WHERE id = 40;")" == 1 ]]; then
    ok "subscription back on: the settle finishes and b's row is at a"
  else
    fail "subscription back on: settle exit $rc, row 40 at a: $(q a postgres "SELECT count(*) FROM rd_t WHERE id = 40;")"
  fi
fi

if [[ $fails -gt 0 ]]; then
  echo "test-replication-delay: $fails failure(s)"
  exit 1
fi
echo "test-replication-delay: ok"
