# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C32. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): while cut off, B's console refuses an edit of an org A owns, A's
# edit is accepted, and after heal both sites hold A's display name.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/org-registry/orgs (at A before the cut, so the org is owned by A)
# and POST /api/org-registry/orgs/{id}/update. With a site configured the org
# store refuses an edit at a site that does not own the org (ErrNotOwnerSite,
# ops/goat-id-console/internal/orgstore), answered 409 with the code not_owner.

ORG="h-$(xid | cut -c1-10)"
EXPECT=""

seed() {
  con a POST /api/org-registry/orgs "$(jq -cn --arg id "$ORG" '{id: $id, display_name: "seeded", kind: "vendor", nation: "USA"}')" > /dev/null
}
write_a() { con_status a POST "/api/org-registry/orgs/$ORG/update" '{"display_name": "edited at a"}' > "$SCRATCH/a"; }
write_b() { con_status b POST "/api/org-registry/orgs/$ORG/update" '{"display_name": "edited at b"}' > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: edit at the owner site" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: edit off the owner site" "$(cat "$SCRATCH/b")" "409 not_owner"
  for s in a b; do
    expect_eq "$s: owner of $ORG" "$(q "$s" id_console_orgs "SELECT owner_site FROM orgs WHERE id = '$ORG';")" site_a
    expect_eq "$s: display name of $ORG" "$(q "$s" id_console_orgs "SELECT display_name FROM orgs WHERE id = '$ORG';")" "edited at a"
  done
}
