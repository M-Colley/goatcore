# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P59. Class 1: new rows with site-unique or derived ids.
# Pass beyond the common conditions (inventory §10, "One row for a line sent
# to both sites"): while cut off, a pod sends the same ledger line (its seq 1)
# to A and to B, both sites record it, and after heal both sites hold one row
# for that line under one id.
#
# Driven by: SQL in the shape of the registry's RecordLocalRule
# (ops/goat-zenoh-portal/internal/registry/carriage.go), the write behind
# POST /api/carriage/pods/{pod_slot}/ledger. The insert names no id: design
# §5.3 derives a local rule's id from (pod_slot, seq), so the two records are
# one row. Both sites wrote that row, so Spock keeps one at each site.

POD="pod-$(xid)"
EXPECT="a portal_registry resolution carriage_local_rules insert_exists:apply_remote 1
b portal_registry resolution carriage_local_rules insert_exists:keep_local 1"

line() { # line <site>  -> the recorded row's id, or "refused: <reason>"
  local out
  if out="$(reg "$1" "INSERT INTO carriage_local_rules (pod_slot, seq, entry, action, source_slot, until, reason,
                        authority_identity, entry_ts, received_at)
                      VALUES ('$POD', 1, '{\"seq\":1,\"action\":\"allow\"}', 'allow', 'src-$POD', $(( $(now_s) + 86400 )),
                        'partition harness', 'pod-authority', $(now_s), $(now_s))
                      RETURNING id;" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(grep -E 'ERROR|DETAIL' <<<"$out" | sed -E 's/^.*(ERROR|DETAIL): *//' | paste -sd ' ' -)"
  fi
}
write_a() { line a > "$SCRATCH/a"; }
write_b() { line b > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: recording the line while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo accepted)" accepted
  done
  expect_eq "the id the two sites gave the line" "$(cat "$SCRATCH/b")" "$(cat "$SCRATCH/a")"
  for s in a b; do
    expect_eq "$s: rows for the line" "$(reg "$s" "SELECT count(*) FROM carriage_local_rules WHERE pod_slot = '$POD';")" 1
  done
  expect_eq "the line's id at B" \
    "$(reg b "SELECT coalesce(string_agg(id, ','), '') FROM carriage_local_rules WHERE pod_slot = '$POD';")" \
    "$(reg a "SELECT coalesce(string_agg(id, ','), '') FROM carriage_local_rules WHERE pod_slot = '$POD';")"
}
