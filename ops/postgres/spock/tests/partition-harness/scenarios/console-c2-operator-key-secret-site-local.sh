# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C27, design island-mode-multi-writer.md §3.2: an operator key's secret
# stays at the site that approved it.
# Pass beyond the common conditions: A holds the approved key's secret in
# operator_key_secrets, a table no replication set carries (schema version 9);
# no operator_keys row at either site holds it; B's database holds it in no
# table, while cut off or after heal; and the key reads active at both sites.
#
# Driven by: the real console's machine API at A (../admin-stores.sh), all
# before the cut, so B holds A's row: A admits the person, the runner's
# principal files the request, and a second principal approves it, as the
# two-person rule requires. The secret is read from A's operator_key_secrets
# into the run's scratch directory and is never printed.

WHO="c27-secret-$RUN"
EXPECT=""

seed() {
  local id
  con_admit a "$WHO" "$WHO@example.org" > /dev/null
  con_opkey_request a "$WHO" > "$SCRATCH/request"
  id="$(awk '{print $3}' "$SCRATCH/request")"
  echo "$id" > "$SCRATCH/id"
  con_decide a "$id" approve > "$SCRATCH/approve"
  (umask 077; cdb a "SELECT secret FROM operator_key_secrets WHERE key_id = '$id';" > "$SCRATCH/token")
}
holding_at() { # holding_at <site>  -> "<operator_keys rows> <operator_key_secrets rows>" at that site that hold the secret
  local t; t="$(cat "$SCRATCH/token")"
  [[ -n "$t" ]] || { echo "no secret held at a"; return; }
  cdb "$1" "SELECT (SELECT count(*) FROM operator_keys o WHERE strpos(row_to_json(o)::text, '$t') > 0)
             || ' ' || (SELECT count(*) FROM operator_key_secrets s WHERE s.secret = '$t');"
}
write_b() { holding_at b > "$SCRATCH/b-cut"; }

check() {
  local s id; id="$(cat "$SCRATCH/id")"
  expect_eq "a: request filed before the cut" "$(awk '{print $1, $2}' "$SCRATCH/request")" "200 -"
  expect_eq "a: approval before the cut" "$(cat "$SCRATCH/approve")" "200 -"
  expect_eq "a: rows holding the secret (operator_keys, operator_key_secrets)" "$(holding_at a)" "0 1"
  expect_eq "b: rows holding the secret while cut off" "$(cat "$SCRATCH/b-cut")" "0 0"
  expect_eq "b: rows holding the secret after heal" "$(holding_at b)" "0 0"
  for s in a b; do
    expect_eq "$s: $WHO's key after heal" \
      "$(cdb "$s" "SELECT status || ' ' || owner_site FROM operator_keys WHERE id = '$id';")" "active site_a"
  done
}
