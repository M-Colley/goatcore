# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C42, K3, K10. ADR 1205 D6: an administrator's recovery code or link for
# a person is made only at the site that owns the identity; the person's own
# password change is theirs to make at any site.
#
# Driven by: Kratos's admin API (`POST /admin/recovery/code`, as the id
# console's MintRecoveryLink sends it) at A, the owner, and at B; the
# self-service settings flow at B (a password change), a second later. A owns
# the identity, which holds a password.
#
# Pass beyond the common conditions: A's mint is made; B's is refused and B
# holds no recovery code for the identity; the person's password change at B
# succeeds, and after heal both sites hold the password B saved.

EMAIL="o4-$RUN@harness.test"
EXPECT=""

kpub() { # kpub <site> <curl args...>  -> the body from the site's public endpoint
  local s="$1"; shift
  docker run --rm --network "container:$PFX-kratos-$s" --entrypoint curl "$IMAGE" \
    -s -H 'Accept: application/json' -H 'Content-Type: application/json' "$@"
}
login_token() { # login_token <site>  -> a session token, or nothing
  local f
  f=$(kpub "$1" http://127.0.0.1:4433/self-service/login/api | jq -r .id)
  kpub "$1" -d "{\"method\":\"password\",\"identifier\":\"$EMAIL\",\"password\":\"harness-Passw0rd-not-secret\"}" \
    "http://127.0.0.1:4433/self-service/login?flow=$f" | jq -r '.session_token // empty'
}
pwhash() { # pwhash <site>  -> the identity's stored password hash
  kr "$1" "SELECT c.config->>'hashed_password' FROM identity_credentials c
             JOIN identity_credential_types t ON t.id = c.identity_credential_type_id
            WHERE c.identity_id = '$(cat "$SCRATCH/id")' AND t.name = 'password';"
}
codes() { kr "$1" "SELECT count(*) FROM identity_recovery_codes WHERE identity_id = '$(cat "$SCRATCH/id")' AND code_type = 1;"; }

seed() {
  local id i; id=$(kratos_create a "$EMAIL" "O4 person"); echo "$id" > "$SCRATCH/id"
  for i in $(seq 1 40); do [[ -n "$(pwhash b)" ]] && break; sleep 1; done
  login_token b > "$SCRATCH/tok"
  pwhash a > "$SCRATCH/hash0"
}
mint() { kapi "$1" POST /admin/recovery/code "{\"identity_id\":\"$(cat "$SCRATCH/id")\"}" >/dev/null 2>&1 && echo minted || echo refused; }
write_a() { mint a > "$SCRATCH/a-mint"; }
write_b() {
  local tok sf; sleep 1; tok=$(cat "$SCRATCH/tok")
  mint b > "$SCRATCH/b-mint"
  sf=$(kpub b -H "X-Session-Token: $tok" http://127.0.0.1:4433/self-service/settings/api | jq -r .id)
  kpub b -H "X-Session-Token: $tok" -d '{"method":"password","password":"harness-Passw0rd-4-not-secret"}' \
    "http://127.0.0.1:4433/self-service/settings?flow=$sf" | jq -r '.state // .error.code // "none"' > "$SCRATCH/b-pw"
  pwhash b > "$SCRATCH/hash-b"
}

check() {
  expect_eq "a: the owner's admin recovery code" "$(cat "$SCRATCH/a-mint")" minted
  expect_eq "b: an admin recovery code at a non-owner" "$(cat "$SCRATCH/b-mint")" refused
  expect_eq "b: admin recovery codes held for the identity" "$(codes b)" 0
  expect_eq "b: the person's own password change" "$(cat "$SCRATCH/b-pw")" success
  if [[ "$(cat "$SCRATCH/hash-b")" == "$(cat "$SCRATCH/hash0")" ]]; then fail "b: the password change left the old hash"; fi
  expect_eq "a: the password B saved" "$(pwhash a)" "$(cat "$SCRATCH/hash-b")"
  expect_eq "b: the password B saved" "$(pwhash b)" "$(cat "$SCRATCH/hash-b")"
}
