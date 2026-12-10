# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P3-P5. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): while cut off, each site edits the display name, sponsorship and
# labels of an org A registered; B's portal refuses each edit (409
# not_owner_site, naming site_a), and after heal A's values stand at both sites.
#
# Driven through the portal's routes (reg_api): PATCH /api/orgs/{vendor},
# POST /api/orgs/{vendor}/sponsorship and PUT /api/orgs/{vendor}/labels, whose
# registry writes the store refuses at a site that does not own the org
# (vendors.owner_site, registry schema version 17).

V="h$(xid | cut -c1-9)"
EXPECT=""

seed() { # an org A registered, sponsorship-authorized at A
  reg_sites; reg_org a "$V"
  reg a "UPDATE vendors SET sponsor_authorized = 1, sponsor_max_tier = 'browse' WHERE prefix = '$V';" >/dev/null
}
edit() { # edit <site>  -> the three answers on one line
  local s="$1"
  {
    reg_api "$s" PATCH "/api/orgs/$V" "{\"display_name\": \"edited at $s\"}"
    reg_api "$s" POST "/api/orgs/$V/sponsorship" '{"authorized": false}'
    reg_api "$s" PUT "/api/orgs/$V/labels" "{\"fidelity\": \"$([[ $s == a ]] && echo notional || echo real)\"}"
  } | paste -sd' ' -
  cp "$SCRATCH/reg_api.message" "$SCRATCH/$s.message"
}
write_a() { edit a > "$SCRATCH/a"; }
write_b() { edit b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: A's edits (name, sponsorship, labels)" "$(cat "$SCRATCH/a")" "200 - 200 - 200 -"
  expect_eq "b: B's edits (name, sponsorship, labels)" "$(cat "$SCRATCH/b")" \
    "409 not_owner_site 409 not_owner_site 409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/b.message")" 1
  for s in a b; do
    expect_eq "$s: display name of $V" "$(reg "$s" "SELECT display_name FROM vendors WHERE prefix = '$V';")" "edited at a"
    expect_eq "$s: sponsorship of $V" "$(reg "$s" "SELECT sponsor_authorized FROM vendors WHERE prefix = '$V';")" 0
    expect_eq "$s: fidelity label of $V" "$(reg "$s" "SELECT label_fidelity FROM vendors WHERE prefix = '$V';")" notional
    expect_eq "$s: owner of $V" "$(reg "$s" "SELECT owner_site FROM vendors WHERE prefix = '$V';")" site_a
  done
}
