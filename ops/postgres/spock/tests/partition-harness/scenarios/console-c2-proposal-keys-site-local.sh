# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C8, design island-mode-multi-writer.md §3.2: a person's NetBird keys
# (the setup key and the handset key) stay at the proposal's owner site.
# Pass beyond the common conditions: A holds both keys in
# onboard_proposal_keys, a table no replication set carries (schema version
# 10); no onboard_proposals row at either site holds either key; B's database
# holds them in no table, while cut off or after heal; and the proposal reads
# onboarded, owned by A, at both sites.
#
# Driven by: the real console's machine API at A (../admin-stores.sh), all
# before the cut, so B holds A's row: A admits the person, claims the
# proposal and records the runner's onboarded result with two synthetic keys.

WHO="c8-keys-$RUN"
SETUP="c8-setup-$RUN"
HANDSET="c8-handset-$RUN"
EXPECT=""

seed() {
  local id
  id="$(con_admit a "$WHO" "$WHO@example.org")"
  echo "$id" > "$SCRATCH/id"
  con_status a POST "/api/onboard/proposals/$id/claim" '{}' > "$SCRATCH/claim"
  con_status a POST "/api/onboard/proposals/$id/result" \
    "$(jq -cn --arg s "$SETUP" --arg h "$HANDSET" '{status: "onboarded", setup_key: $s, handset_key: $h}')" > "$SCRATCH/result"
}
holding_at() { # holding_at <site>  -> "<onboard_proposals rows> <onboard_proposal_keys rows>" at that site that hold either key
  cdb "$1" "SELECT (SELECT count(*) FROM onboard_proposals p
                     WHERE strpos(row_to_json(p)::text, '$SETUP') > 0 OR strpos(row_to_json(p)::text, '$HANDSET') > 0)
             || ' ' || (SELECT count(*) FROM onboard_proposal_keys k
                     WHERE k.setup_key = '$SETUP' AND k.handset_key = '$HANDSET');"
}
write_b() { holding_at b > "$SCRATCH/b-cut"; }

check() {
  local s id; id="$(cat "$SCRATCH/id")"
  expect_eq "a: claim before the cut" "$(cat "$SCRATCH/claim")" "200 -"
  expect_eq "a: onboarded result before the cut" "$(cat "$SCRATCH/result")" "200 -"
  expect_eq "a: rows holding the keys (onboard_proposals, onboard_proposal_keys)" "$(holding_at a)" "0 1"
  expect_eq "b: rows holding the keys while cut off" "$(cat "$SCRATCH/b-cut")" "0 0"
  expect_eq "b: rows holding the keys after heal" "$(holding_at b)" "0 0"
  for s in a b; do
    expect_eq "$s: $WHO's proposal after heal" \
      "$(cdb "$s" "SELECT status || ' ' || owner_site FROM onboard_proposals WHERE id = '$id';")" "onboarded site_a"
  done
}
