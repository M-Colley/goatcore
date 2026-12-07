#!/usr/bin/env bash
# spock-cut-off.sh <container> <database>
#
# Whether this site is cut off from the others, read from its own Spock
# subscriptions for one database (island mode, ADR 1165; design
# island-mode-multi-writer.md §3, class 5). It reads catalog functions only
# and writes nothing.
#
# Prints one line and exits:
#   0  "replicating: <n> subscription(s)"   every subscription is replicating
#   0  "one site: no Spock"                  the database has no Spock: nothing to be cut off from
#   0  "one site: no subscription"           Spock, but this site subscribes to no other
#   3  "cut off: <name> <status>, ..."       a subscription that is not replicating
#   2  "cannot read: <why>"                  the state cannot be read: a caller refuses, as if cut off
#   4  "cannot read: <why>"                  Spock is on the database, its subscriptions cannot be read:
#                                            as 2, and the site may be one of several (a caller with no
#                                            declared hub refuses)
#
# A caller that creates or deletes class 5 state (netbird-acl-cutover.yml) runs
# it on the site's primary and refuses on any exit but 0. The partition harness
# runs it against a site it has cut off.
set -uo pipefail

if [ $# -ne 2 ] || [ -z "$1" ] || [ -z "$2" ]; then
  echo "usage: spock-cut-off.sh <container> <database>" >&2
  exit 2
fi
container=$1
db=$2

# A fixed, catalog-first search path and no role a database owner could set,
# as join-readiness.yml reads: a database a login owns cannot steer the read.
q() {
  docker exec \
    -e PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' \
    "$container" psql -X -v ON_ERROR_STOP=1 -U postgres -d "$db" -AtF'|' -c "$1"
}

if ! has=$(q "SELECT to_regnamespace('spock') IS NOT NULL" 2>&1); then
  echo "cannot read: $container/$db: $(printf '%s' "$has" | tail -1)"
  exit 2
fi
if [ "$has" = "f" ]; then
  echo "one site: no Spock"
  exit 0
fi
if [ "$has" != "t" ]; then
  echo "cannot read: $container/$db: unexpected answer '$has'"
  exit 2
fi
if ! subs=$(q "SELECT subscription_name, status FROM spock.sub_show_status() ORDER BY 1" 2>&1); then
  echo "cannot read: $container/$db: Spock is present, its subscriptions are not: $(printf '%s' "$subs" | tail -1)"
  exit 4
fi
if [ -z "$subs" ]; then
  echo "one site: no subscription"
  exit 0
fi
n=0
bad=""
while IFS='|' read -r name status; do
  [ -n "$name" ] || continue
  n=$((n + 1))
  if [ "$status" != "replicating" ]; then
    bad="${bad:+$bad, }$name ${status:-unknown}"
  fi
done <<EOF
$subs
EOF
if [ -n "$bad" ]; then
  echo "cut off: $bad"
  exit 3
fi
echo "replicating: $n subscription(s)"
exit 0
