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
# sites after heal. Within one cut the owner's credential rows win
# (island-mode-write-inventory.md section 11): A's save carried the identity's
# credentials too, so B's password change is lost at heal and the person
# makes it again. The password set before the cut signs in at both sites and
# B's new one at neither, and each site holds one password row. Built by the
# owner's re-assert after heal: A re-issues the identity and B takes it whole.

EMAIL="o1-$RUN@harness.test"
# The crossing: B's save deleted credential ids A had already replaced
# (delete_delete:skip at A), and A's save cannot apply at B (B's identifier
# insert holds the key; the transaction is discarded there). A, the owner,
# then re-issues the identity: B drops its own rows first, so the owner's
# deletes find nothing (delete_delete:skip at B).
EXPECT="
a kratos resolution identity_credential_identifiers delete_delete:skip 1
a kratos resolution identity_credentials delete_delete:skip 1
b kratos exception identities UPDATE:other 1
b kratos exception identity_credential_identifiers DELETE:other 1
b kratos exception identity_credential_identifiers INSERT:unique 1
b kratos exception identity_credentials DELETE:other 1
b kratos exception identity_credentials INSERT:other 1
b kratos resolution identities update_update:keep_local 1
b kratos resolution identity_credential_identifiers delete_delete:skip 2
b kratos resolution identity_credentials delete_delete:skip 1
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
    if [[ -n "$(login_token "$s" harness-Passw0rd-not-secret)" ]]; then ok "$s: the owner's password signs in"
    else fail "$s: the owner's password does not sign in"; fi
    if [[ -z "$(login_token "$s" harness-Passw0rd-3-not-secret)" ]]; then ok "$s: B's password from the cut does not sign in"
    else fail "$s: B's password from the cut signs in"; fi
    expect_eq "$s: password rows" "$(kr "$s" "SELECT count(*) FROM identity_credentials c JOIN identity_credential_types t
                ON t.id = c.identity_credential_type_id WHERE c.identity_id = '$id' AND t.name = 'password';")" 1
  done
}
