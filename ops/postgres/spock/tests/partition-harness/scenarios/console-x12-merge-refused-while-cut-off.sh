# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C35. Rule X12: a merge that rewrites many rows.
# Pass beyond the common conditions (inventory §10, "Merge refused while cut
# off; accepted after heal"): two orgs X and Y made at A before the cut; while
# cut off, A merges X into Y and B merges Y into X, and both sites refuse;
# after heal, A merges X into Y, and X is absorbed into Y at both sites.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh):
# POST /api/org-registry/orgs at A before the cut, then
# POST /api/org-registry/orgs/{id}/merge (MergeOrg,
# ops/goat-id-console/internal/orgstore/merge.go) at each site while cut off,
# and at A after heal.

X="x12-x-$RUN"
Y="x12-y-$RUN"
EXPECT=""

org() { # org <site> <id>
  con "$1" POST /api/org-registry/orgs "$(jq -cn --arg id "$2" '{id: $id, display_name: $id, kind: "vendor", nation: "USA"}')" > /dev/null
}
merge() { # merge <site> <loser> <winner>  -> "<http status> <error code>"
  con_status "$1" POST "/api/org-registry/orgs/$2/merge" \
    "$(jq -cn --arg w "$3" '{into: $w, justification: "partition harness", acknowledge_governance_union: true}')"
}
refused() { [[ "$1" == 200\ * ]] && echo "accepted: $1" || echo refused; }

seed() { org a "$X"; org a "$Y"; }
write_a() { merge a "$X" "$Y" > "$SCRATCH/a"; }
write_b() { merge b "$Y" "$X" > "$SCRATCH/b"; }
after_heal() { merge a "$X" "$Y" > "$SCRATCH/heal"; }

check() {
  local s
  expect_eq "a: merge of X into Y while cut off" "$(refused "$(cat "$SCRATCH/a")")" refused
  expect_eq "b: merge of Y into X while cut off" "$(refused "$(cat "$SCRATCH/b")")" refused
  expect_eq "a: merge of X into Y after heal" "$(cat "$SCRATCH/heal")" "200 -"
  for s in a b; do
    expect_eq "$s: status of X" "$(q "$s" id_console_orgs "SELECT status FROM orgs WHERE id = '$X';")" absorbed
    expect_eq "$s: status of Y" "$(q "$s" id_console_orgs "SELECT status FROM orgs WHERE id = '$Y';")" active
  done
}
