# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P26. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10, "Two grant rows"): while
# cut off, each site grants the same org view of one producer, and after heal
# both grants are at both sites.
#
# Driven by: SQL in the shape of the registry's CreateGrant
# (ops/goat-zenoh-portal/internal/registry/grants.go): one grants row whose id
# is "grant-" and random hex, so two sites never pick the same id.

ORG="h$(xid | cut -c1-8)"
GA="grant-$(xid)"
GB="grant-$(xid)"
EXPECT=""

grant() { # grant <site> <id>
  reg "$1" "INSERT INTO grants (id, grantee_kind, grantee_id, producer, granted_by, effective_from, created_at)
            VALUES ('$2', 'org', '$ORG', '$ORG-producer', 'partition-harness', $(now_s), $(now_s));"
}
write_a() { grant a "$GA"; }
write_b() { grant b "$GB"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: grants to $ORG" "$(reg "$s" "SELECT count(*) FROM grants WHERE grantee_id = '$ORG';")" 2
  done
}
