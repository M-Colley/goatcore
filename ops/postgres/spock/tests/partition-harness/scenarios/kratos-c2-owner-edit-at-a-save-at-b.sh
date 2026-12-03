# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K2, K12. ADR 1205 D6: a person's identity is edited only at the site
# that owns it, and that edit is the value at every site. A write another site
# may make (the person's own password change) saves the whole identity row
# there, traits included.
#
# Driven by: Kratos's admin API at A (the owner's trait edit), Kratos's
# self-service settings flow at B (a password change), B a second later.
#
# Pass beyond the common conditions: the owner's name is the value at both
# sites after heal, and B's new password signs the person in at both.

EMAIL="o1-$RUN@harness.test"
EXPECT="
b kratos resolution identities update_update:keep_local 1
"

kpub() { # kpub <site> <curl args...>  -> the body from the site's public endpoint
  local s="$1"; shift
  docker run --rm --network "container:$PFX-kratos-$s" --entrypoint curl "$IMAGE" \
    -s -H 'Accept: application/json' -H 'Content-Type: application/json' "$@"
}
login_token() { # login_token <site> <password>  -> a session token, or nothing
  local f
  f=$(kpub "$1" http://127.0.0.1:4433/self-service/login/api | jq -r .id)
  kpub "$1" -d "{\"method\":\"password\",\"identifier\":\"$EMAIL\",\"password\":\"$2\"}" \
    "http://127.0.0.1:4433/self-service/login?flow=$f" | jq -r '.session_token // empty'
}

seed() {
  kratos_create a "$EMAIL" "O1 person" > "$SCRATCH/id"
  login_token b harness-Passw0rd-not-secret > "$SCRATCH/tok"
}
write_a() { kapi a PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"O1 set by the owner"}]' >/dev/null; }
write_b() {
  local tok sf; sleep 1; tok=$(cat "$SCRATCH/tok")
  sf=$(kpub b -H "X-Session-Token: $tok" http://127.0.0.1:4433/self-service/settings/api | jq -r .id)
  kpub b -H "X-Session-Token: $tok" -d '{"method":"password","password":"harness-Passw0rd-3-not-secret"}' \
    "http://127.0.0.1:4433/self-service/settings?flow=$sf" | jq -r '.state // .error.code // "none"' > "$SCRATCH/b-pw"
}

check() {
  local s id; id=$(cat "$SCRATCH/id")
  expect_eq "b: the person's password change" "$(cat "$SCRATCH/b-pw")" success
  for s in a b; do
    expect_eq "$s: name" "$(kname "$s" "$id")" "O1 set by the owner"
    if [[ -n "$(login_token "$s" harness-Passw0rd-3-not-secret)" ]]; then ok "$s: B's new password signs in"
    else fail "$s: B's new password does not sign in"; fi
  done
}
