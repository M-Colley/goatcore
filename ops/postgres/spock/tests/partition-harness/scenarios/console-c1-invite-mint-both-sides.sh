# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C12, C38. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10, "Two invites"): while cut
# off, each site's console mints an invite, and after heal both invites are at
# both sites.
#
# Driven by: the real console's machine API, POST /api/onboard/invite, which
# mints an invite with a random "inv-" id. The response carries the invite's
# one-time token; only its id is kept, and nothing of it is printed.

EXPECT=""

mint() { # mint <site>  -> the invite id
  con "$1" POST /api/onboard/invite "{\"env\": \"$CONSOLE_ENV\"}" | jq -r .id
}
write_a() { mint a > "$SCRATCH/a"; }
write_b() { mint b > "$SCRATCH/b"; }

check() {
  local s id
  for id in "$(cat "$SCRATCH/a")" "$(cat "$SCRATCH/b")"; do
    expect_eq "an invite id was returned" "$([[ "$id" == inv-* ]] && echo yes || echo "no: $id")" yes
    for s in a b; do
      expect_eq "$s: invite $id" "$(cdb "$s" "SELECT count(*) FROM onboard_invites WHERE id = '$id';")" 1
    done
  done
}
