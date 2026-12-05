# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P28. Rule X8: writes made automatically at every site with random ids.
# Pass beyond the common conditions (inventory §10, "One pool handle"): while
# cut off, each site creates the first multi-publisher topic of one org, which
# mints the org's pool; after heal the org has one pool handle at both sites,
# and both topics are under it.
#
# Driven by: the portal's own CreateMultipubTopic
# (ops/goat-zenoh-portal/internal/registry/multipub_topics.go), the write
# behind POST /api/access/multipub-topics, run at each site (reg_go
# multipub). EnsureOrgMultipubPool mints the pool under PoolHandleForOrg, a
# hash of the org, so both sites insert the same pool row: Spock records the
# second insert of it at each site as insert_exists. Each topic keeps its own
# random id; they are two topics.

ORG="h$(xid | cut -c1-8)"
EXPECT="a portal_registry resolution org_multipub_pools insert_exists:apply_remote 1
b portal_registry resolution org_multipub_pools insert_exists:keep_local 1"

write_a() { reg_go a multipub "$ORG" "first at a" site_a > /dev/null; }
write_b() { reg_go b multipub "$ORG" "first at b" site_b > /dev/null; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: pool handles for $ORG" "$(reg "$s" "SELECT count(*) FROM org_multipub_pools WHERE org = '$ORG';")" 1
    expect_eq "$s: multi-publisher topics of $ORG" "$(reg "$s" "SELECT count(*) FROM multipub_topics WHERE org = '$ORG';")" 2
    expect_eq "$s: topics of $ORG under no pool of the org" \
      "$(reg "$s" "SELECT count(*) FROM multipub_topics t WHERE t.org = '$ORG'
                     AND NOT EXISTS (SELECT 1 FROM org_multipub_pools p WHERE p.org = t.org AND p.pool_handle = t.pool_handle);")" 0
  done
}
