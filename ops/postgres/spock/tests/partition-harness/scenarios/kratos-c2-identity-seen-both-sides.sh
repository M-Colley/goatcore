# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Class 2. A person's last activity at each site (docs/design/phoenix-provenance.md
# §4). Kratos sessions stay at the site where the person logged in, so each
# site records the date of each person's latest login there in
# goat_identity_seen (identity-seen/kratos.sql), from a trigger on sessions
# (hub-authority/kratos.sql), one row per person and site; the rows replicate
# in ory_narrow.
#
# Driven by: Kratos's own APIs.
#   seed: A creates the identity; it replicates.
#   A, cut off: the person logs in at A's Kratos (the API login flow,
#     password method).
#   B, cut off: the person logs in at B's Kratos.
# Pass beyond the common conditions: after heal both sites hold two rows for
# the identity, one naming site_a and one naming site_b, each dated today,
# and no row names another site. Each row has one writer, so nothing
# resolves.

EMAIL="seen-$RUN@harness.test"
EXPECT=""

kpublic() { # kpublic <site> <curl args...> -> body, then the http status
  local s="$1"; shift
  docker run --rm --network "container:$PFX-kratos-$s" --entrypoint curl "$IMAGE" \
    -s -o - -w '\n%{http_code}' -H 'Accept: application/json' "$@"
}
login_at() { # login_at <site> -> session token
  local flow
  flow=$(kpublic "$1" "http://127.0.0.1:4433/self-service/login/api" | sed '$d' | jq -r .id)
  kpublic "$1" -H 'Content-Type: application/json' \
    -d "$(jq -cn --arg e "$EMAIL" '{method:"password", identifier:$e, password:"harness-Passw0rd-not-secret"}')" \
    "http://127.0.0.1:4433/self-service/login?flow=$flow" | sed '$d' | jq -r .session_token
}

seed() { kratos_create a "$EMAIL" "Seen person" > "$SCRATCH/id"; }
write_a() {
  [[ -n "$(login_at a)" ]] || { echo "::error::a: no session token"; return 1; }
  expect_eq "a: its own row while cut off" \
    "$(kr a "SELECT string_agg(site, ',' ORDER BY site) FROM goat_identity_seen WHERE identity_id='$(cat "$SCRATCH/id")';")" site_a
}
write_b() {
  [[ -n "$(login_at b)" ]] || { echo "::error::b: no session token"; return 1; }
  expect_eq "b: its own row while cut off" \
    "$(kr b "SELECT string_agg(site, ',' ORDER BY site) FROM goat_identity_seen WHERE identity_id='$(cat "$SCRATCH/id")';")" site_b
}

check() {
  local id s; id=$(cat "$SCRATCH/id")
  for s in a b; do
    expect_eq "$s: a row from each site" \
      "$(kr "$s" "SELECT string_agg(site, ',' ORDER BY site) FROM goat_identity_seen WHERE identity_id='$id';")" site_a,site_b
    expect_eq "$s: both dated today" \
      "$(kr "$s" "SELECT count(*) FROM goat_identity_seen WHERE identity_id='$id' AND seen_on = current_date;")" 2
  done
}
