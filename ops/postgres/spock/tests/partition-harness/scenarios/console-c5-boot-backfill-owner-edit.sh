# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C30 and C37. Class 5: a data backfill made once, at the row's owner site.
# Pass beyond the common conditions (inventory §10, "Owner's edit survives the
# backfill"): a legacy proposal and a legacy org that site B owns are edited at
# B while the sites are cut off; then B's console restarts, then the hub's (A).
# After heal B's edits and the backfilled values stand at both sites, the hub's
# start left B's rows as they were, and no resolution is logged.
#
# Driven by: the real console at each site (../admin-stores.sh). The rows are
# filed at B before the cut and turned back to what an older console left: a
# proposal with no org_source whose invite pinned an org, and an org with no
# sector and an alpha-2 nation. While cut off B makes two owner writes through
# its console (a sponsor approval of the proposal, an org rename), then its
# console restarts, then the hub's. A backfill writes the whole row, so a
# rewrite of B's row at the hub committed after B's edits would replace them
# when the sites heal (Spock's last update wins).

ORG="c37-own-$RUN"
EXPECT=""

restart() { # restart <site>   the console at that site stops and starts again, so both stores' Open run
  local port="CONSOLE_PORT_$1"
  docker restart -t 5 "$PFX-console-$1" >/dev/null
  for _ in $(seq 1 60); do curl -fs -o /dev/null "http://127.0.0.1:${!port}/healthz" && return 0; sleep 0.5; done
  echo "the console at site $1 did not come back after its restart" >&2
  docker logs "$PFX-console-$1" 2>&1 | tail -20 >&2
  return 1
}
rows() { # rows <site>  -> "<status> <org_source> | <display name> | <sector> <nation>", '-' for empty
  local p o
  p="$(cdb "$1" "SELECT status || ' ' || coalesce(nullif(org_source, ''), '-') FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';")"
  o="$(q "$1" id_console_orgs "SELECT display_name || ' | ' || coalesce(nullif(sector, ''), '-') || ' ' || coalesce(nullif(nation, ''), '-') FROM orgs WHERE id = '$ORG';")"
  echo "$p | $o"
}

seed() {
  con_intake b "c30-own-$RUN" "c30-own-$RUN@example.org" > "$SCRATCH/id"
  cdb b "UPDATE onboard_proposals SET org_source = '' WHERE id = '$(cat "$SCRATCH/id")';
         INSERT INTO onboard_invites (id, created_at, sponsor, env, token_hash, prebound_json, expires_at, status, consumed_at, proposal_id)
         VALUES ('inv-c30-own-$RUN', $(now_s), 'harness-sponsor', '$CONSOLE_ENV', '$(xid)', '{\"org\": \"$ORG\"}',
                 $(( $(now_s) + 86400 )), 'submitted', $(now_s), '$(cat "$SCRATCH/id")');" >/dev/null
  con b POST /api/org-registry/orgs "$(jq -cn --arg id "$ORG" '{id: $id, display_name: "seeded", kind: "vendor", nation: "USA"}')" >/dev/null
  q b id_console_orgs "UPDATE orgs SET sector = '', nation = 'US' WHERE id = '$ORG';" >/dev/null
}
write_b() {
  # B's owner writes, then B's start, then the hub's: the hub's start is the
  # last write to B's rows if it writes them at all.
  con_status b POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/sponsor-approve" '{}' > "$SCRATCH/b.approve"
  con_status b POST "/api/org-registry/orgs/$ORG/update" '{"display_name": "renamed at b"}' > "$SCRATCH/b.rename"
  restart b
  cdb b "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';" > "$SCRATCH/b.status"
  rows b > "$SCRATCH/b.rows"
  restart a
  rows a > "$SCRATCH/a.rows"
}

check() {
  local s want
  want="$(cat "$SCRATCH/b.status") sponsor | renamed at b | commercial USA"
  expect_eq "b: sponsor approval of its own proposal" "$(cat "$SCRATCH/b.approve")" "200 -"
  expect_eq "b: rename of its own org" "$(cat "$SCRATCH/b.rename")" "200 -"
  expect_eq "b: its start backfilled its own rows after its edits" "$(cat "$SCRATCH/b.rows")" "$want"
  expect_eq "a: the hub's start left B's rows as they were" "$(cat "$SCRATCH/a.rows")" "proposed - | seeded | - US"
  for s in a b; do
    expect_eq "$s: B's rows after heal" "$(rows "$s")" "$want"
  done
}
