# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C47. Rule X11: a revocation whose effect lives in a table no repset
# carries. Kratos sessions are per site (ory-narrow-repset excludes
# public.sessions), so ending a person's sessions at one site leaves the
# sessions the person holds at another valid. Ledger kind kratos.sessions,
# whose arrival at a site re-runs the delete there.
#
# Driven by: Kratos's own APIs.
#   seed: A creates the identity; it replicates.
#   B, cut off: the person logs in at B's Kratos (the API login flow,
#     password method) and holds a session token.
#   A, cut off: the person holds a session at A too (Kratos answers 404 to
#     the revoke for an identity with no session at that site); the console's
#     RevokeIdentitySessions (C47, `POST /users/{id}/revoke-sessions`, and
#     after a group change): `DELETE /admin/identities/{id}/sessions` at A's
#     Kratos.
# Pass beyond the common conditions: after heal, B's Kratos no longer accepts
# the session token (whoami 401), and no active session for the identity is
# left at B.

EMAIL="x11-$RUN@harness.test"
EXPECT=""

# kpublic <site> <curl args...> -> "<http status>" on the first line, the body
# after it, from the site's own public endpoint (as kratos-x13 reaches it).
kpublic() {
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
whoami_at() { # whoami_at <site> <token> -> http status
  kpublic "$1" -H "X-Session-Token: $2" "http://127.0.0.1:4433/sessions/whoami" | tail -1
}

seed() { kratos_create a "$EMAIL" "X11 person" > "$SCRATCH/id"; }
write_b() {
  login_at b > "$SCRATCH/token-b"
  expect_eq "b: session token works before the revoke reaches B" "$(whoami_at b "$(cat "$SCRATCH/token-b")")" 200
}
write_a() {
  login_at a > "$SCRATCH/token-a"
  kapi a DELETE "/admin/identities/$(cat "$SCRATCH/id")/sessions" >/dev/null
  expect_eq "a: session token refused once A revokes" "$(whoami_at a "$(cat "$SCRATCH/token-a")")" 401
}

check() {
  local id; id=$(cat "$SCRATCH/id")
  expect_eq "b: session token refused after heal" "$(whoami_at b "$(cat "$SCRATCH/token-b")")" 401
  expect_eq "b: active sessions for the identity" \
    "$(kr b "SELECT count(*) FROM sessions WHERE identity_id='$id' AND active;")" 0
}
