# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C42, K3, K10. Rule X13: a credential handed to a person that only one
# site can redeem. One site only: the issuing site.
#
# Driven by: Kratos's own APIs. A mints, for an identity it owns, the two
# credentials the minting paths hand out: a recovery link
# (`POST /admin/recovery/link`: K3, goat-cli admin.rs mint_recovery_link; K10,
# operator-onboard.yml) and a recovery code (`POST /admin/recovery/code`: C42,
# the id console's MintRecoveryLink). Each lives in a recovery flow and its
# token or code (selfservice_recovery_flows, identity_recovery_tokens,
# identity_recovery_codes). ory-narrow-repset lists the flows table as
# excluded and carries neither of the others, so they stay at A. B is handed
# the same link and code and presents them to its own public endpoint.
#
# Pass beyond the common conditions: B's Kratos refuses both, before heal
# (cut off, or inside the replication delay) and after heal, and A's redeems
# both. The other half of X13, the link naming the issuing site's host and the
# outbound mail queue recording the site, is not built and is not checked
# here.

EMAIL="x13-$RUN@harness.test"
EXPECT=""

# kpublic <site> <curl args...>  -> "<http status> <redirect> <body>", from the
# site's own public endpoint (published to no host port, so curl runs in the
# Kratos container's network namespace, from the harness image).
kpublic() {
  local s="$1"; shift
  local out
  out=$(docker run --rm --network "container:$PFX-kratos-$s" --entrypoint curl "$IMAGE" \
    -s -o - -w '\n%{http_code} %{redirect_url}' -H 'Accept: application/json' "$@")
  printf '%s %s' "${out##*$'\n'}" "${out%$'\n'*}"
}
open_link() { kpublic "$1" "$(cat "$SCRATCH/link")"; }
send_code() {
  kpublic "$1" -H 'Content-Type: application/json' -d "{\"method\":\"code\",\"code\":\"$(cat "$SCRATCH/code")\"}" \
    "http://127.0.0.1:4433/self-service/recovery?flow=$(cat "$SCRATCH/code-flow")"
}
# Redeemed: Kratos sends the browser on to a settings flow (a 303 for the
# link; a 422 browser_location_change_required for the code, as it answers a
# JSON client). Refused: no such flow at this site.
redeemed() { case "$1" in 303\ *settings*|422\ *browser_location_change_required*settings*) return 0 ;; esac; return 1; }
refused_at() { # refused_at <site> <when>
  local r
  r=$(open_link "$1")
  if redeemed "$r"; then fail "$1 $2: opened a recovery link minted at A"
  elif [[ "$r" == 404\ * ]]; then ok "$1 $2: the recovery link is refused (404, no such flow)"
  else fail "$1 $2: the recovery link got an unexpected answer: ${r:0:160}"; fi
  r=$(send_code "$1")
  if redeemed "$r"; then fail "$1 $2: redeemed a recovery code minted at A"
  elif [[ "$r" == *"could not be found"* ]]; then ok "$1 $2: the recovery code is refused (the flow could not be found)"
  else fail "$1 $2: the recovery code got an unexpected answer: ${r:0:160}"; fi
}

seed() { kratos_create a "$EMAIL" "X13 person" > "$SCRATCH/id"; }
write_a() {
  local id; id=$(cat "$SCRATCH/id")
  kapi a POST /admin/recovery/link "{\"identity_id\":\"$id\"}" | jq -r .recovery_link > "$SCRATCH/link"
  kapi a POST /admin/recovery/code "{\"identity_id\":\"$id\"}" > "$SCRATCH/minted"
  jq -r '.recovery_link | capture("flow=(?<f>[0-9a-f-]+)").f' "$SCRATCH/minted" > "$SCRATCH/code-flow"
  jq -r .recovery_code "$SCRATCH/minted" > "$SCRATCH/code"
}
# Before heal: across a cut (the default), or inside the replication delay
# (HARNESS_MODE=delay, gate row I6), where the subscriptions stay on.
write_b() { refused_at b "$([[ "${MODE:-cut}" == delay ]] && echo "inside the delay" || echo "while cut off")"; }
# After heal: B still refuses both, and A, the issuing site, redeems both.
# Done here, not in check, so whatever a redemption writes is replicated
# before the drift check.
after_heal() {
  refused_at b "after heal"
  open_link a > "$SCRATCH/link-at-a"
  send_code a > "$SCRATCH/code-at-a"
}

check() {
  local f
  for f in "$(sed -n 's/.*flow=\([0-9a-f-]*\).*/\1/p' "$SCRATCH/link")" "$(cat "$SCRATCH/code-flow")"; do
    expect_eq "a: recovery flow $f" "$(kr a "SELECT count(*) FROM selfservice_recovery_flows WHERE id='$f';")" 1
    expect_eq "b: recovery flow $f" "$(kr b "SELECT count(*) FROM selfservice_recovery_flows WHERE id='$f';")" 0
  done
  if redeemed "$(cat "$SCRATCH/link-at-a")"; then ok "a: the issuing site opens its own recovery link"
  else fail "a: did not open its own recovery link: $(head -c 160 "$SCRATCH/link-at-a")"; fi
  if redeemed "$(cat "$SCRATCH/code-at-a")"; then ok "a: the issuing site redeems its own recovery code"
  else fail "a: did not redeem its own recovery code: $(head -c 160 "$SCRATCH/code-at-a")"; fi
}
