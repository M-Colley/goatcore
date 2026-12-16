# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C48. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10): while cut off, each
# site's console mints a recovery code for an identity that site owns, and
# after heal both mint records are at both sites, each stamped with the site
# that minted it.
#
# Driven by: the operator's web form POST /users/{id}/recovery-link (op,
# through the trusted proxy, ../admin-stores.sh), whose handler mints the code
# at that site's Kratos and records it through mintRecoveryRecorded, which
# writes a row of recovery_code_mints with a random id. The code itself lives
# only in that site's Kratos (C42, rule X13); the page that shows it is not
# kept.

EXPECT=""

# Use fresh identities with no enrolled credentials so the direct mint path
# applies. Explicit empty groups keep them below the operator's tier ceiling.
seed() {
  kratos_create a "c48-a-$RUN@example.org" "C48 person A" '{"groups": []}' first-enrolment > "$SCRATCH/id-a"
  kratos_create b "c48-b-$RUN@example.org" "C48 person B" '{"groups": []}' first-enrolment > "$SCRATCH/id-b"
}
mint() { # mint <site>   the mint at that site, for the identity it owns: its page and HTTP status into $SCRATCH
  local out
  out="$(op "$1" POST "/users/$(cat "$SCRATCH/id-$1")/recovery-link?idp=tenant" -w '\n%{http_code}' \
    --data-urlencode "csrf=$(op_csrf "$1")")"
  printf '%s\n' "${out%$'\n'*}" > "$SCRATCH/page-$1"
  printf '%s\n' "${out##*$'\n'}" > "$SCRATCH/status-$1"
}
write_a() { mint a; }
write_b() { mint b; }

check() {
  local m s id
  for m in a b; do
    id="$(cat "$SCRATCH/id-$m")"
    expect_eq "the mint at $m answered" "$(cat "$SCRATCH/status-$m")" 200
    [[ "$(cat "$SCRATCH/status-$m")" == 200 ]] || sed 's/<[^>]*>//g' "$SCRATCH/page-$m" | grep -m5 '[a-z]' || true
    for s in a b; do
      expect_eq "$s: the mint record for $m's identity" \
        "$(cdb "$s" "SELECT count(*) || ' ' || string_agg(site || ' ' || minter, ',') FROM recovery_code_mints WHERE subject = '$id';")" \
        "1 site_$m operator@example.org"
    done
  done
}
