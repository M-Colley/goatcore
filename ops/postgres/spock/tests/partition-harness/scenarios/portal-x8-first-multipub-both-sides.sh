# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P28. Rule X8: writes made automatically at every site with random ids.
# Pass beyond the common conditions (inventory §10, "One pool handle"): while
# cut off, each site creates the first multi-publisher topic of one org, which
# mints the org's pool; after heal the org has one pool handle at both sites,
# and both topics are under it.
#
# Driven by: SQL in the shape of the registry's CreateMultipubTopic and
# EnsureOrgMultipubPool (ops/goat-zenoh-portal/internal/registry/multipub_topics.go):
# the pool handle is random hex, as newOpaqueID mints it. The portal's own code
# is not exercised; the design's derived handle, hash(salt, org), is I1's, and
# this scenario moves to the portal's code with it.

ORG="h$(xid | cut -c1-8)"
EXPECT=""

first_topic() { # first_topic <site>   EnsureOrgMultipubPool, then the topic under the site's handle
  local h
  h="$(reg "$1" "SELECT pool_handle FROM org_multipub_pools WHERE org = '$ORG';")"
  if [[ -z "$h" ]]; then
    h="$(xid)$(xid)"
    reg "$1" "INSERT INTO org_multipub_pools (pool_handle, org, created_by, created_at)
              VALUES ('$h', '$ORG', 'site_$1', $(now_s));"
  fi
  reg "$1" "INSERT INTO multipub_topics (topic_id, org, pool_handle, display_name, created_by, created_at)
            VALUES ('$(xid)$(xid)', '$ORG', '$h', 'first at $1', 'site_$1', $(now_s));"
}
write_a() { first_topic a; }
write_b() { first_topic b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: pool handles for $ORG" "$(reg "$s" "SELECT count(*) FROM org_multipub_pools WHERE org = '$ORG';")" 1
    expect_eq "$s: topics of $ORG under no pool of the org" \
      "$(reg "$s" "SELECT count(*) FROM multipub_topics t WHERE t.org = '$ORG'
                     AND NOT EXISTS (SELECT 1 FROM org_multipub_pools p WHERE p.org = t.org AND p.pool_handle = t.pool_handle);")" 0
  done
}
