# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K2, K12 (and C43). ADR 1205 D6: a person's identity is edited only at
# the site that owns it (metadata_admin.owner_site, D5); any other site's edit
# is refused, naming the owner. One site only: the record's owner.
#
# Driven by: Kratos's own admin API, as `goat admin` (K2, a JSON PATCH of
# traits) and operator-tier-onboard.yml (K12, a JSON PATCH adding to
# metadata_public/groups, in both of its forms: the whole metadata_public
# object, and an append to groups for an identity that has them) send it, and
# Kratos's self-service settings flow. A owns the identity and gives it a
# group before the cut, so the append has its parent at B. While cut off (or
# inside the replication delay) A edits the name and B tries the edits.
#
# Pass beyond the common conditions: B's Kratos refuses both edits before and
# after heal, and the refusal B's store gives names the owner; B's
# self-service profile edit is refused after heal; A's edit reaches B (the
# owner's change applies by replication); the name and groups agree at both
# sites. A login at B for A's identity still succeeds, and so do the writes a
# non-owner keeps: the person's own password change at B and a deactivation
# at B (a revocation), on an identity Kratos created without metadata, whose
# metadata columns it saves back as jsonb null. goat_identity_resave (the
# identity_resave directive's function) is refused at B.

EMAIL="k2-$RUN@harness.test"
EXPECT=""

# kcode <site> <METHOD> <path> [json]  -> the HTTP status of Kratos's admin API
kcode() {
  local port="KRATOS_ADMIN_$1"
  curl -s -o /dev/null -w '%{http_code}' -X "$2" "http://127.0.0.1:${!port}$3" \
    -H 'Content-Type: application/json' ${4:+-d "$4"}
}
# kpub <site> <curl args...>  -> the body from the site's public endpoint
# (published to no host port: curl runs in the Kratos container's network).
kpub() {
  local s="$1"; shift
  docker run --rm --network "container:$PFX-kratos-$s" --entrypoint curl "$IMAGE" \
    -s -H 'Accept: application/json' -H 'Content-Type: application/json' "$@"
}
login_token() { # login_token <site>  -> a session token for the identity's password
  local f
  f=$(kpub "$1" http://127.0.0.1:4433/self-service/login/api | jq -r .id)
  kpub "$1" -d "{\"method\":\"password\",\"identifier\":\"$EMAIL\",\"password\":\"harness-Passw0rd-not-secret\"}" \
    "http://127.0.0.1:4433/self-service/login?flow=$f" | jq -r '.session_token // empty'
}
groups() { kr "$1" "SELECT coalesce(metadata_public->'groups', '[]'::jsonb) FROM identities WHERE id = '$(cat "$SCRATCH/id")';"; }
b_tries() { # b_tries <when>  -> each of B's edits, refused or not
  local id c; id=$(cat "$SCRATCH/id")
  c=$(kcode b PATCH "/admin/identities/$id" '[{"op":"replace","path":"/traits/name","value":"K2 set at B"}]')
  echo "trait $c" >> "$SCRATCH/b-$1"
  c=$(kcode b PATCH "/admin/identities/$id" '[{"op":"add","path":"/metadata_public","value":{"groups":["harness-operators"]}}]')
  echo "group $c" >> "$SCRATCH/b-$1"
  groups b > "$SCRATCH/b-$1.parent"  # the append's parent, which B must hold
  c=$(kcode b PATCH "/admin/identities/$id" '[{"op":"add","path":"/metadata_public/groups/-","value":"harness-operators"}]')
  echo "group-append $c" >> "$SCRATCH/b-$1"
}

seed() {
  local _
  kratos_create a "$EMAIL" "K2 person" > "$SCRATCH/id"
  kapi a PATCH "/admin/identities/$(cat "$SCRATCH/id")" \
    '[{"op":"add","path":"/metadata_public","value":{"groups":["harness-base"]}}]' >/dev/null
  for _ in $(seq 1 40); do [[ "$(groups b)" == '["harness-base"]' ]] && return 0; sleep 1; done
  fail "b: the owner's group did not arrive within 40 s"
}
write_a() { kapi a PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"K2 set by the owner"}]' >/dev/null; }
write_b() { b_tries before; }
after_heal() { b_tries after; }

check() {
  local id when what code err tok sf out
  id=$(cat "$SCRATCH/id")
  for when in before after; do
    expect_eq "b $when heal: the group the append adds to" "$(cat "$SCRATCH/b-$when.parent")" '["harness-base"]'
    while read -r what code; do
      if [[ "$code" == 2* ]]; then fail "b $when heal: the $what edit was accepted ($code)"
      else ok "b $when heal: the $what edit is refused ($code)"; fi
    done < "$SCRATCH/b-$when"
  done
  err=$(kr b "UPDATE identities SET traits = jsonb_set(traits, '{name}', '\"K2 by SQL at B\"') WHERE id = '$id';" 2>&1 || true)
  if [[ "$err" == *"owned by site_a"* ]]; then ok "b: the store's refusal names the owner (site_a)"
  else fail "b: the store's answer does not name the owner: ${err:0:200}"; fi
  err=$(kr b "SELECT goat_identity_resave('$id');" 2>&1 || true)
  if [[ "$err" == *"owned by site_a"* ]]; then ok "b: goat_identity_resave is refused at the non-owner, naming the owner"
  else fail "b: goat_identity_resave at the non-owner: ${err:0:200}"; fi
  tok=$(login_token b)
  if [[ -n "$tok" ]]; then ok "b: a login for A's identity still succeeds"; else fail "b: a login for A's identity failed"; fi
  sf=$(kpub b -H "X-Session-Token: $tok" http://127.0.0.1:4433/self-service/settings/api | jq -r .id)
  out=$(kpub b -H "X-Session-Token: $tok" \
    -d "{\"method\":\"profile\",\"traits\":{\"email\":\"$EMAIL\",\"name\":\"K2 self-service at B\"}}" \
    "http://127.0.0.1:4433/self-service/settings?flow=$sf" | jq -r '.state // .error.code // "none"')
  if [[ "$out" == success ]]; then fail "b: a self-service profile edit was accepted"
  else ok "b: a self-service profile edit is refused ($out)"; fi
  sf=$(kpub b -H "X-Session-Token: $tok" http://127.0.0.1:4433/self-service/settings/api | jq -r .id)
  out=$(kpub b -H "X-Session-Token: $tok" \
    -d '{"method":"password","password":"harness-Passw0rd-2-not-secret"}' \
    "http://127.0.0.1:4433/self-service/settings?flow=$sf" | jq -r '.state // .error.code // "none"')
  expect_eq "b: the person's own password change" "$out" success
  code=$(kcode b PATCH "/admin/identities/$id" '[{"op":"replace","path":"/state","value":"inactive"}]')
  if [[ "$code" == 2* ]]; then ok "b: a deactivation is accepted ($code)"; else fail "b: a deactivation was refused ($code)"; fi
  expect_eq "b: state" "$(kr b "SELECT state FROM identities WHERE id = '$id';")" inactive
  for s in a b; do
    expect_eq "$s: name" "$(kname "$s" "$id")" "K2 set by the owner"
    expect_eq "$s: groups" "$(groups "$s")" '["harness-base"]'
  done
}
