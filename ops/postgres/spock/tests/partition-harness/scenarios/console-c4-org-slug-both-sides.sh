# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C31, C34. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry, resolved
# by org merge after heal"): while cut off, each site's console registers an
# org under one slug, with different facts, and after heal the slug is one entry
# in the resolution queue at each site; neither registration is lost without one.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/org-registry/orgs. The slug is the orgs primary key, so on heal
# Spock keeps one row by last write and records the other in spock.resolutions;
# the queue is the value_collisions view of design §3.1.

ORG="h-$(xid | cut -c1-10)"
EXPECT="a id_console_orgs resolution orgs insert_exists:apply_remote 1
b id_console_orgs resolution orgs insert_exists:keep_local 1"

create() { # create <site>
  con_status "$1" POST /api/org-registry/orgs \
    "$(jq -cn --arg id "$ORG" --arg n "registered at $1" '{id: $id, display_name: $n, kind: "vendor", nation: "USA"}')"
}
write_a() { create a > "$SCRATCH/a"; }
write_b() { sleep 1; create b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: registration while cut off" "$(cat "$SCRATCH/a")" "201 -"
  expect_eq "b: registration while cut off" "$(cat "$SCRATCH/b")" "201 -"
  for s in a b; do
    expect_eq "$s: queue entries for $ORG" "$(queue_entries "$s" id_console_orgs orgs "$ORG")" 1
  done
}
