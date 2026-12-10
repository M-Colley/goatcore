# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row K14. Rule X11: a revocation whose effect lives in a table no repset
# carries. Hydra's consents (hydra_oauth2_flow) and the tokens issued under
# them are per site (ory-narrow-repset carries hydra_client and hydra_jwk
# only), so revoking a person's consent at one site leaves the consents and
# tokens the person holds at another valid. Ledger kind hydra.consent, whose
# arrival at a site ends the subject's consents and tokens there.
#
# Driven by: Hydra's own APIs at A, SQL at B.
#   seed: A creates the OAuth2 client; it replicates.
#   B, cut off: the person holds a consent with an access, refresh and
#     authorization-code token at B. B runs no Hydra in the harness, so the
#     rows are written as Hydra writes them (columns of the pinned image),
#     in the client's network (nid), which replicated with the client.
#   A, cut off: the person logs in and consents at A's Hydra (login and
#     consent accepted through the admin API, as a login app does), gets
#     tokens, and the consent is revoked as ops/scripts/revoke-stale-consent.sh
#     does: `DELETE /admin/oauth2/auth/sessions/consent?subject=...&all=true`.
# Pass beyond the common conditions: after heal, no consent of the subject
# and no token issued under one is left at B; A's access token is inactive.

SUBJECT="x11-$RUN"
CLIENT="x11-client-$RUN"
SECRET="harness-client-secret-not-secret"
REDIRECT="http://127.0.0.1:9/cb"
EXPECT=""

# hpublic <curl args...>: a request to A's Hydra public endpoint from inside
# its network namespace, with the scenario's cookie jar. Run as this user, so
# the jar in $SCRATCH is writable: Hydra's login and consent need its CSRF
# cookies back.
hpublic() {
  docker run --rm -u "$(id -u):$(id -g)" --network "container:$PFX-hydra-a" -v "$SCRATCH:/j" --entrypoint curl "$IMAGE" \
    -sS -b /j/jar -c /j/jar "$@"
}
hredirect() { hpublic -o /dev/null -w '%{redirect_url}' "$1"; }
held_b() { # held_b -> "<flows> <tokens>" of the subject at B
  hy b "SELECT (SELECT count(*) FROM hydra_oauth2_flow WHERE subject='$SUBJECT') || ' ' ||
               ((SELECT count(*) FROM hydra_oauth2_access WHERE subject='$SUBJECT') +
                (SELECT count(*) FROM hydra_oauth2_refresh WHERE subject='$SUBJECT') +
                (SELECT count(*) FROM hydra_oauth2_code WHERE subject='$SUBJECT'));"
}

seed() {
  hapi POST /admin/clients "$(jq -cn --arg c "$CLIENT" --arg s "$SECRET" --arg r "$REDIRECT" \
    '{client_id:$c, client_secret:$s, grant_types:["authorization_code","refresh_token"], response_types:["code"],
      scope:"openid offline_access", redirect_uris:[$r], token_endpoint_auth_method:"client_secret_post"}')" >/dev/null
}
write_b() {
  local cc="x11-b-$RUN" t
  hy b "INSERT INTO hydra_oauth2_flow(login_challenge, login_verifier, login_csrf, subject, request_url, login_skip,
          client_id, requested_at, oidc_context, state, login_remember, login_remember_for, acr, login_was_used,
          forced_subject_identifier, context, consent_challenge_id, consent_skip, consent_verifier, consent_csrf,
          consent_remember, consent_remember_for, consent_handled_at, session_access_token, session_id_token,
          consent_was_used, nid, requested_scope, granted_scope, login_extend_session_lifespan,
          login_error, consent_error, amr)
        SELECT 'l-$cc', 'lv-$cc', 'lc-$cc', '$SUBJECT', 'http://127.0.0.1:4444/oauth2/auth', false,
          '$CLIENT', now() AT TIME ZONE 'UTC', '{}', 6, true, 0, '', true,
          '', '{}', '$cc', false, 'cv-$cc', 'ccsrf-$cc',
          true, 0, now() AT TIME ZONE 'UTC', '{}', '{}',
          true, nid, '[\"openid\",\"offline_access\"]', '[\"openid\",\"offline_access\"]', false,
          '{}', '{}', '[]'
          FROM hydra_client WHERE id = '$CLIENT';" >/dev/null
  for t in access refresh code; do
    hy b "INSERT INTO hydra_oauth2_$t(signature, request_id, requested_at, client_id, scope, granted_scope, form_data,
            session_data, subject, active, nid, challenge_id)
          SELECT '$t-$cc', '$cc', now() AT TIME ZONE 'UTC', '$CLIENT', 'openid offline_access', 'openid offline_access', '',
            '{}', '$SUBJECT', true, nid, '$cc' FROM hydra_client WHERE id = '$CLIENT';" >/dev/null
  done
  expect_eq "b: the subject's consent and tokens before the revoke reaches B" "$(held_b)" "1 3"
}
write_a() {
  local u code
  u=$(hredirect "http://127.0.0.1:4444/oauth2/auth?client_id=$CLIENT&response_type=code&scope=openid+offline_access&redirect_uri=$REDIRECT&state=x11-state-$RUN")
  u=$(hapi PUT "/admin/oauth2/auth/requests/login/accept?login_challenge=${u##*login_challenge=}" \
        "$(jq -cn --arg s "$SUBJECT" '{subject:$s, remember:true}')" | jq -r .redirect_to)
  u=$(hredirect "$u")
  u=$(hapi PUT "/admin/oauth2/auth/requests/consent/accept?consent_challenge=${u##*consent_challenge=}" \
        '{"grant_scope":["openid","offline_access"],"remember":true,"remember_for":0}' | jq -r .redirect_to)
  u=$(hredirect "$u"); code=$(sed -E 's/.*[?&]code=([^&]+).*/\1/' <<<"$u")
  hpublic -X POST "http://127.0.0.1:4444/oauth2/token" -d grant_type=authorization_code -d "code=$code" \
    -d "redirect_uri=$REDIRECT" -d "client_id=$CLIENT" -d "client_secret=$SECRET" | jq -r .access_token > "$SCRATCH/token-a"
  expect_eq "a: access token active before the revoke" "$(introspect_a)" true
  curl -fsS -X DELETE "http://127.0.0.1:$HYDRA_ADMIN/admin/oauth2/auth/sessions/consent?subject=$SUBJECT&all=true" >/dev/null
  expect_eq "a: access token inactive once A revokes" "$(introspect_a)" false
  expect_eq "a: the revoke is recorded once" \
    "$(hy a "SELECT count(*) FROM goat_revocations WHERE kind='hydra.consent' AND subject_id='$SUBJECT';")" 1
}
introspect_a() {
  curl -fsS -X POST "http://127.0.0.1:$HYDRA_ADMIN/admin/oauth2/introspect" --data-urlencode "token=$(cat "$SCRATCH/token-a")" | jq -r .active
}

check() {
  expect_eq "b: the subject's consents and tokens after heal" "$(held_b)" "0 0"
  expect_eq "b: the revoke arrived once" \
    "$(hy b "SELECT count(*) FROM goat_revocations WHERE kind='hydra.consent' AND subject_id='$SUBJECT';")" 1
  expect_eq "a: access token still inactive after heal" "$(introspect_a)" false
}
