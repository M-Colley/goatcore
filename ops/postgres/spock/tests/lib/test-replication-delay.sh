#!/usr/bin/env bash
# Tests replication-delay.sh: a delay injected between the two Spock sites of
# two-site.sh holds each site's changes back from the other for that long,
# both ways, and clearing it restores prompt replication (gate row I6).
#
# Part 1 needs no Docker: a delay that is not a whole number of seconds, or
# with no database named, is refused before anything is changed.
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
# it is applied once, with no exception.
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
fi

if [[ $fails -gt 0 ]]; then
  echo "test-replication-delay: $fails failure(s)"
  exit 1
fi
echo "test-replication-delay: ok"
