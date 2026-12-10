# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C36. Class 1: new rows with derived ids.
# Pass beyond the common conditions (inventory §10, "One override row"): while
# cut off, each site records the same negative match pair (an org name that is
# not a given org), and after heal both sites hold one override row for it.
#
# Driven by: SQL in the shape of the org store's RecordNegativePair
# (ops/goat-id-console/internal/orgstore/match.go): one org_match_overrides row
# keyed on (name_norm, org_id), written ON CONFLICT DO NOTHING. The org is
# registered through A's console before the cut, so it is at both sites.

ORG="h-$(xid | cut -c1-10)"
NAME="harness-name-$(xid | cut -c1-8)"
# The same key arrives at each site on heal: Spock keeps one row by last write
# and records it. Both rows name the same pair, so nothing is lost.
EXPECT="a id_console_orgs resolution org_match_overrides insert_exists:apply_remote 1
b id_console_orgs resolution org_match_overrides insert_exists:keep_local 1"

seed() {
  con a POST /api/org-registry/orgs "$(jq -cn --arg id "$ORG" '{id: $id, display_name: "seeded", kind: "vendor", nation: "USA"}')" > /dev/null
}
pair() { # pair <site>
  q "$1" id_console_orgs "INSERT INTO org_match_overrides (name_norm, org_id, recorded_at, actor)
                          VALUES ('$NAME', '$ORG', $(now_s), 'site_$1') ON CONFLICT (name_norm, org_id) DO NOTHING;"
}
write_a() { pair a; }
write_b() { sleep 1; pair b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: override rows for $NAME" \
      "$(q "$s" id_console_orgs "SELECT count(*) FROM org_match_overrides WHERE name_norm = '$NAME' AND org_id = '$ORG';")" 1
  done
}
