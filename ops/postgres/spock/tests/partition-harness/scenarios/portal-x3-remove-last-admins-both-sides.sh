# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P30. Rule X3: an invariant across rows, checked at write time.
# Pass beyond the common conditions (inventory §10, "Zero-admin org in the
# queue"): an org with two active govern admins; while cut off, A removes one
# and B removes the other, each site's last-admin check counting two; after
# heal both removals are kept (never auto-undone) and the org is one entry in
# the resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's RemoveGovernAdmin
# (ops/goat-zenoh-portal/internal/registry/govern.go), the write behind
# POST /api/access/govern-admins/{id}/remove: count the org's active admins,
# refuse at one, else end-date the row. The portal's own handler is not
# exercised.

ORG="hg$(xid | cut -c1-8)"
ID1="gadm-$(xid)"
ID2="gadm-$(xid)"
EXPECT=""

seed() {
  reg a "INSERT INTO govern_admins (id, org, identity_id, nominated_by, created_at)
         VALUES ('$ID1', '$ORG', '$(xid)', 'partition-harness', $(now_s)),
                ('$ID2', '$ORG', '$(xid)', 'partition-harness', $(now_s));"
}
remove() { # remove <site> <nomination id>
  if (($(reg "$1" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND status = 'active';") <= 1)); then
    echo "refused: last admin"; return 0
  fi
  reg "$1" "UPDATE govern_admins SET status = 'removed', removed_at = $(now_s), removed_by = 'site_$1'
            WHERE id = '$2' AND status = 'active';"
  echo removed
}
write_a() { remove a "$ID1" > "$SCRATCH/a"; }
write_b() { remove b "$ID2" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: removal while cut off" "$(cat "$SCRATCH/$s")" removed
  done
  for s in a b; do
    expect_eq "$s: active admins of $ORG" \
      "$(reg "$s" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND status = 'active';")" 0
    expect_eq "$s: queue entries for $ORG" "$(queue_entries "$s" portal_registry govern_admins "$ORG")" 1
  done
}
