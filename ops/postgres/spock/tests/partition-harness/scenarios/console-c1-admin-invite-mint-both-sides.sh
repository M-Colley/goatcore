# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C38. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10): while cut off, each
# site's console mints an admin invite, and after heal both invites are at
# both sites.
#
# Driven by: the operator's web form POST /invites at each site (op, through
# the trusted proxy, ../admin-stores.sh), which writes a row of admin_invites
# with a random "ainv-" id and only the token's SHA-256. Each invite is bound
# to an address of its own, by which its id is found; the minted page, which
# carries the token, is not kept.

EXPECT=""

mint() { # mint <site>  -> the new admin invite's id
  local email="c38-$1-$RUN@example.org"
  op "$1" POST /invites -o /dev/null \
    --data-urlencode "csrf=$(op_csrf "$1")" --data-urlencode "preset_groups=data.view.notional" \
    --data-urlencode "ttl_hours=24" --data-urlencode "email=$email"
  cdb "$1" "SELECT id FROM admin_invites WHERE email = '$email';"
}
write_a() { mint a > "$SCRATCH/a"; }
write_b() { mint b > "$SCRATCH/b"; }

check() {
  local s id
  for id in "$(cat "$SCRATCH/a")" "$(cat "$SCRATCH/b")"; do
    expect_eq "an admin invite id was minted" "$([[ "$id" == ainv-* ]] && echo yes || echo "no: $id")" yes
    for s in a b; do
      expect_eq "$s: admin invite $id" "$(cdb "$s" "SELECT count(*) FROM admin_invites WHERE id = '$id';")" 1
    done
  done
}
