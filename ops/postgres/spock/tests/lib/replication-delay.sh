# shellcheck shell=bash
# Replication delay between the two Spock sites of two-site.sh, injected per
# database (gate row I6; docs/design/island-mode-write-inventory.md §11).
# Sourced after two-site.sh, which provides q and the subscription names
# (sub_b_to_a at site a, sub_a_to_b at site b); not run on its own.
#
# A cut (ts_cut) stops replication: each site writes alone until the heal.
# A delay keeps it running, late: each site applies the other's changes
# <seconds> after they were committed, so two writers at two sites inside that
# window each write without having seen the other's change, and each change
# arrives at the other site while it is live. That is the case a write path
# meets on a slow link between two connected sites, which a cut does not show.
#
# Spock (5.0) sets a subscription's apply delay only when it creates it
# (spock.sub_create's apply_delay). The delay is the subscription's
# sub_apply_delay in spock.subscription, which the apply worker reads when it
# starts; so rd_delay writes it there and restarts the worker
# (sub_disable / sub_enable, immediate). Nothing is dropped or resynced, so
# the slots and origins of the sites are those the harness created.
#
# A restart while the worker holds changes back replays the held
# transaction, which the apply then discards as a duplicate (a Spock
# exception_log row), so rd_clear first waits for every held change to be
# applied (rd_settle), then restarts.
#
#   rd_delay <seconds> <db>...   both directions late by <seconds> (0 = none)
#   rd_settle <db>...            wait until each site has applied the other's
#                                changes, the held ones included: at most the
#                                delay plus RD_SETTLE_MARGIN seconds (90) a
#                                site; past that it names the site and the
#                                database, runs the caller's sync_diag
#                                <site> <db> <what failed> if there is one,
#                                and returns 1. RD_SETTLE_QUIET=1 (a
#                                cleanup's mode): no report, every site and
#                                database is still settled, then returns 1
#                                if any wait timed out
#   rd_clear <db>...             settle, then no delay, as the sites were created
#   rd_get <site a|b> <db>       the apply delay the site's subscription holds now

rd_sub() { # rd_sub <site a|b>  -> the subscription at that site
  case "$1" in
    a) echo sub_b_to_a ;;
    b) echo sub_a_to_b ;;
    *) echo "rd_sub: site '$1' is not a or b" >&2; return 2 ;;
  esac
}

rd_delay() { # rd_delay <seconds> <db>...
  local secs="$1"; shift
  case "$secs" in
    ''|*[!0-9]*) echo "rd_delay: '$secs' is not a whole number of seconds" >&2; return 2 ;;
  esac
  [[ $# -gt 0 ]] || { echo "rd_delay: name at least one database" >&2; return 2; }
  local db s sub
  for db in "$@"; do
    for s in a b; do
      sub="$(rd_sub "$s")"
      q "$s" "$db" "UPDATE spock.subscription SET sub_apply_delay = interval '$secs seconds' WHERE sub_name = '$sub';" >/dev/null
      q "$s" "$db" "SELECT spock.sub_disable('$sub', immediate := true);" >/dev/null
      q "$s" "$db" "SELECT spock.sub_enable('$sub', immediate := true);" >/dev/null
    done
  done
  ts_wait_replicating "$@"
}

rd_settle() { # rd_settle <db>...
  local db s secs t limit what margin="${RD_SETTLE_MARGIN:-90}" rc=0
  for db in "$@"; do
    secs=0
    for s in a b; do
      t="$(rd_get "$s" "$db")"; [[ "$t" -gt "$secs" ]] && secs="$t"
    done
    limit=$((secs + margin))
    for s in a b; do
      ts_wait_confirmed "$s" "$db" "$limit" && continue
      if [[ "${RD_SETTLE_QUIET:-}" == 1 ]]; then rc=1; continue; fi
      what="rd_settle: the wait for site $s's slots to confirm in database $db did not finish in ${limit}s (the ${secs}s delay + ${margin}s)"
      if declare -F sync_diag >/dev/null; then sync_diag "$s" "$db" "$what"; else echo "::error::$what" >&2; fi
      return 1
    done
  done
  return "$rc"
}

rd_clear() { # rd_clear <db>...
  rd_settle "$@"
  rd_delay 0 "$@"
}

rd_get() { # rd_get <site a|b> <db>
  local sub; sub="$(rd_sub "$1")" || return
  q "$1" "$2" "SELECT extract(epoch FROM sub_apply_delay)::int FROM spock.subscription WHERE sub_name = '$sub';"
}
