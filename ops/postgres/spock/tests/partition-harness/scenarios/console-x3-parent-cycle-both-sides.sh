# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C33. Rule X3: an invariant across rows, checked at write time.
# Pass beyond the common conditions (inventory §10, "Cycle in the queue"):
# two orgs with no parent; while cut off, A makes the second the first's parent
# and B makes the first the second's parent, each site's cycle check walking
# only its own edges; after heal both edges are kept (never auto-undone) and
# the cycle is one entry in the resolution queue at each site.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/org-registry/orgs, then POST /api/org-registry/orgs/{id}/parent,
# which runs the org store's SetParent (ops/goat-id-console/internal/orgstore):
# it walks up from the would-be parent and refuses an edge that closes a loop.
# With a site the edge's id defaults to a random number (org store schema
# version 4, parentcycles.go), so the two edges made while cut off keep
# different ids, and value_collisions lists the loop once by its lowest org id.

X="h-$(xid | cut -c1-10)"
Y="h-$(xid | cut -c1-10)"
EXPECT=""

org() { # org <site> <id>
  con "$1" POST /api/org-registry/orgs "$(jq -cn --arg id "$2" '{id: $id, display_name: $id, kind: "vendor", nation: "USA"}')" > /dev/null
}
cycle_entries() { # cycle_entries <site>  -> resolution-queue entries naming either org of the cycle
  if [[ "$(q "$1" id_console_orgs "SELECT to_regclass('value_collisions') IS NOT NULL;")" != t ]]; then
    echo "no queue: id_console_orgs has no value_collisions view"; return 0
  fi
  q "$1" id_console_orgs "SELECT count(*) FROM value_collisions WHERE table_name = 'org_parent_edges' AND value IN ('$X', '$Y');"
}

seed() { org a "$X"; org b "$Y"; }
write_a() { con_status a POST "/api/org-registry/orgs/$X/parent" "$(jq -cn --arg p "$Y" '{parent: $p}')" > "$SCRATCH/a"; }
write_b() { con_status b POST "/api/org-registry/orgs/$Y/parent" "$(jq -cn --arg p "$X" '{parent: $p}')" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: parent edge while cut off" "$(cat "$SCRATCH/$s")" "200 -"
  done
  for s in a b; do
    expect_eq "$s: open parent edges between $X and $Y" \
      "$(q "$s" id_console_orgs "SELECT count(*) FROM org_parent_edges WHERE valid_to IS NULL AND org_id IN ('$X', '$Y');")" 2
    expect_eq "$s: queue entries for the cycle" "$(cycle_entries "$s")" 1
  done
}
