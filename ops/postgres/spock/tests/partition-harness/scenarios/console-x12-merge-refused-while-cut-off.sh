# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C35. Rule X12: a merge that rewrites many rows.
# Pass beyond the common conditions (inventory §10, "Merge refused while cut
# off; accepted after heal"): two orgs X and Y made at A, the hub, before the
# cut. A merge is a hub-only write (write_classes.go): B, not the hub, refuses
# its merge of Y into X with 409 write_class_closed in either mode. Across a
# cut A refuses its merge of X into Y with 409 org_merge_cut_off (rule X12)
# and accepts it after heal. Inside the replication delay (HARNESS_MODE=delay)
# no subscription is cut off, so A accepts the merge at once and after heal
# finds X already absorbed (400 org_invalid). Either way X is absorbed into Y
# at both sites.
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

seed() { org a "$X"; org a "$Y"; }
write_a() { merge a "$X" "$Y" > "$SCRATCH/a"; }
write_b() { merge b "$Y" "$X" > "$SCRATCH/b"; }
after_heal() { merge a "$X" "$Y" > "$SCRATCH/heal"; }

check() {
  local s
  expect_eq "b: merge of Y into X, B not the hub" "$(cat "$SCRATCH/b")" "409 write_class_closed"
  if [[ "${MODE:-cut}" == delay ]]; then
    expect_eq "a: merge of X into Y inside the delay" "$(cat "$SCRATCH/a")" "200 -"
    expect_eq "a: merge of X into Y after heal, X already absorbed" "$(cat "$SCRATCH/heal")" "400 org_invalid"
  else
    expect_eq "a: merge of X into Y while cut off" "$(cat "$SCRATCH/a")" "409 org_merge_cut_off"
    expect_eq "a: merge of X into Y after heal" "$(cat "$SCRATCH/heal")" "200 -"
  fi
  for s in a b; do
    expect_eq "$s: status of X" "$(q "$s" id_console_orgs "SELECT status FROM orgs WHERE id = '$X';")" absorbed
    expect_eq "$s: status of Y" "$(q "$s" id_console_orgs "SELECT status FROM orgs WHERE id = '$Y';")" active
  done
}
