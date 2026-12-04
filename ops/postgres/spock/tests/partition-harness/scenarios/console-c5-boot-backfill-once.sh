# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C30 and C37. Class 5: a data backfill that runs once per goatnet, at the hub.
# Pass beyond the common conditions (inventory §10, "Migration applied once"):
# the console restarts at each site while the sites are cut off; a legacy
# proposal and a legacy org are rewritten by the hub's start (A), left as they
# were by B's start, and carry the rewritten values at both sites after heal,
# with no exception or resolution for the rewrite.
#
# Driven by: the real console at each site (../admin-stores.sh), restarted, so
# its stores' Open runs as at any start: onboardstore.Open runs
# backfillOrgSource (ops/goat-id-console/internal/onboardstore/store.go) and
# orgstore.Open runs backfillSectorFromKind and backfillNationAlpha3
# (internal/orgstore/store.go). Before the cut A holds rows those backfills
# rewrite, written as an older console left them: a proposal with no
# org_source whose invite pinned an org, and an org with a legacy kind, no
# sector and an alpha-2 nation.

ORG="c37-org-$RUN"
EXPECT=""

restart() { # restart <site>   the console at that site stops and starts again, so both stores' Open run
  local port="CONSOLE_PORT_$1"
  docker restart -t 5 "$PFX-console-$1" >/dev/null
  for _ in $(seq 1 60); do curl -fs -o /dev/null "http://127.0.0.1:${!port}/healthz" && return 0; sleep 0.5; done
  echo "the console at site $1 did not come back after its restart" >&2
  docker logs "$PFX-console-$1" 2>&1 | tail -20 >&2
  return 1
}
legacy() { # legacy <site>  -> "<org_source of the proposal> <sector of the org> <nation of the org>", '-' for empty
  local p o
  p="$(cdb "$1" "SELECT coalesce(nullif(org_source, ''), '-') FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';")"
  o="$(q "$1" id_console_orgs "SELECT coalesce(nullif(sector, ''), '-') || ' ' || coalesce(nullif(nation, ''), '-') FROM orgs WHERE id = '$ORG';")"
  echo "$p $o"
}

seed() {
  con_intake a "c30-boot-$RUN" "c30-boot-$RUN@example.org" > "$SCRATCH/id"
  # The proposal as a console older than org_source left it, and the invite
  # it came from, whose sponsor pinned an org.
  cdb a "UPDATE onboard_proposals SET org_source = '' WHERE id = '$(cat "$SCRATCH/id")';
         INSERT INTO onboard_invites (id, created_at, sponsor, env, token_hash, prebound_json, expires_at, status, consumed_at, proposal_id)
         VALUES ('inv-c30-$RUN', $(now_s), 'harness-sponsor', '$CONSOLE_ENV', '$(xid)', '{\"org\": \"$ORG\"}',
                 $(( $(now_s) + 86400 )), 'submitted', $(now_s), '$(cat "$SCRATCH/id")');" >/dev/null
  # The org as a registry older than ADR 1151 and the alpha-3 fold left it.
  q a id_console_orgs "INSERT INTO orgs (id, display_name, kind, nation, created_by, created_at, owner_site)
                       VALUES ('$ORG', 'Boot backfill org', 'vendor', 'US', 'partition-harness', $(now_s), 'site_a');" >/dev/null
}
write_a() { restart a; legacy a > "$SCRATCH/a"; }
write_b() { restart b; legacy b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: the hub's start rewrote the legacy rows" "$(cat "$SCRATCH/a")" "sponsor commercial USA"
  expect_eq "b: B's start left the legacy rows as they were" "$(cat "$SCRATCH/b")" "- - US"
  for s in a b; do
    expect_eq "$s: the legacy rows after heal" "$(legacy "$s")" "sponsor commercial USA"
  done
}
