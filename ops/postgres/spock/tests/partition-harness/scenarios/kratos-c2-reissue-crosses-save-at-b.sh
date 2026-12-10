# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K2, C46. The owner's re-assert after heal (island-mode-write-inventory.md
# section 11): the owner re-issues an identity while the person changes the
# password at another site. The re-issue keeps the identity's row ids, so the
# other site's save is taken at the owner; the owner, which re-issued the
# identity in the last hour, queues it again, and its next re-issue carries
# the change to the other site.
#
# Driven by: at A, the identity queued and goat_owner_reassert, as
# spock-hub-directives runs it; at B, a second later, Kratos's self-service
# settings flow (a password change). A owns the identity.
#
# Pass beyond the common conditions: B's new password signs in at both sites,
# each site holds one password row, and the session B held before the cut
# still answers there after the re-issues.

EMAIL="o4-$RUN@harness.test"
# B's save replaced the credential ids the owner's re-issue deletes and
# inserts again; B drops its own rows before the owner's land, so the
# owner's deletes find nothing there (delete_delete:skip at B).
EXPECT="
b kratos resolution identity_credential_identifiers delete_delete:skip 2
b kratos resolution identity_credentials delete_delete:skip 2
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
  kratos_create a "$EMAIL" "O4 person" > "$SCRATCH/id"
  login_token b harness-Passw0rd-not-secret > "$SCRATCH/tok"
}
write_a() {
  local id; id=$(cat "$SCRATCH/id")
  kr a "SELECT goat_owner_reassert_queue('$id', 'fields', 0, false);" >/dev/null
  kr a "SELECT goat_owner_reassert('$id');" > "$SCRATCH/a-reissue"
}
write_b() {
  local tok sf; sleep 1; tok=$(cat "$SCRATCH/tok")
  sf=$(kpub b -H "X-Session-Token: $tok" http://127.0.0.1:4433/self-service/settings/api | jq -r .id)
  kpub b -H "X-Session-Token: $tok" -d '{"method":"password","password":"harness-Passw0rd-4-not-secret"}' \
    "http://127.0.0.1:4433/self-service/settings?flow=$sf" | jq -r '.state // .error.code // "none"' > "$SCRATCH/b-pw"
}

check() {
  local s id; id=$(cat "$SCRATCH/id")
  expect_eq "a: the owner's re-issue" "$(cat "$SCRATCH/a-reissue")" resaved
  expect_eq "b: the person's password change" "$(cat "$SCRATCH/b-pw")" success
  expect_eq "b: the session held before the cut" \
    "$(kpub b -H "X-Session-Token: $(cat "$SCRATCH/tok")" http://127.0.0.1:4433/sessions/whoami | jq -r '.identity.id // .error.code // "none"')" "$id"
  for s in a b; do
    if [[ -n "$(login_token "$s" harness-Passw0rd-4-not-secret)" ]]; then ok "$s: B's new password signs in"
    else fail "$s: B's new password does not sign in"; fi
    expect_eq "$s: password rows" "$(kr "$s" "SELECT count(*) FROM identity_credentials c JOIN identity_credential_types t
                ON t.id = c.identity_credential_type_id WHERE c.identity_id = '$id' AND t.name = 'password';")" 1
  done
}
