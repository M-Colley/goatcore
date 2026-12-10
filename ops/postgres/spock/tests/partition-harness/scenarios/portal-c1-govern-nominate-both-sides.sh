# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P29. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10, "Both nominations
# present"): while cut off, each site nominates a different person as an admin
# of one org, and after heal both nominations are at both sites.
#
# Driven by: SQL in the shape of the registry's govern nomination
# (ops/goat-zenoh-portal/internal/registry/govern.go): one govern_admins row
# whose id is "gadm-" and random hex.

ORG="h$(xid | cut -c1-8)"
NA="gadm-$(xid)"
NB="gadm-$(xid)"
EXPECT=""

nominate() { # nominate <site> <id> <identity>
  reg "$1" "INSERT INTO govern_admins (id, org, identity_id, nominated_by, created_at)
            VALUES ('$2', '$ORG', '$3', 'partition-harness', $(now_s));"
}
write_a() { nominate a "$NA" "$(xid)"; }
write_b() { nominate b "$NB" "$(xid)"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: nominations for $ORG" "$(reg "$s" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND status = 'active';")" 2
  done
}
