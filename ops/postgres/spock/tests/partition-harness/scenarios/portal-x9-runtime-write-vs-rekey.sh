# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P34, P35. Rule X9: a runtime write beside an admin decision.
# Pass beyond the common conditions (inventory §10, "Rekey survives B's runtime
# writes"): an org whose key has no digest yet; while cut off, A rotates the
# key, and at B a caller authenticates with the old key (B learns its digest)
# and downloads the org bundle (the download count); after heal the old key is
# accepted at neither site and the new key at both.
#
# Driven by: SQL in the shape of the registry at schema version 5 and later
# (ops/goat-zenoh-portal/internal/registry/registry.go): UpdateVendorAPIKey
# (portal_rotate_api_key) at A; at B, LearnAPIKeyDigest, a row of the local
# table vendor_api_key_digests, and RecordBundleDownload on the org row. A key
# is accepted when its digest names a live key (portal_vendor_ids_for_digest),
# or, on the bcrypt leg, when it is the org's newest live key with a hash and
# no digest this site knows (LegacyAPIKeyFor).

V="h$(xid | cut -c1-9)"
OLD="$(xid)$(xid)"
NEW="$(xid)$(xid)"
# Only B writes the org row; A's rotation is new key and ledger rows.
EXPECT=""

accepted() { # accepted <site> <key>  -> orgs that key opens at that site
  reg "$1" "SELECT (SELECT count(*) FROM portal_vendor_ids_for_digest('d-$2'))
                 + (SELECT count(*) FROM (
                      SELECT k.api_key_hash FROM vendor_api_keys k JOIN vendors v ON v.id = k.vendor_id
                       WHERE v.prefix = '$V' AND k.api_key_hash <> '' AND k.api_key_sha256 = ''
                         AND NOT EXISTS (SELECT 1 FROM vendor_api_key_digests d WHERE d.key_id = k.id)
                         AND portal_api_key_live(k.id)
                       ORDER BY k.created_at DESC, k.id DESC LIMIT 1) l WHERE l.api_key_hash = 'h-$2');"
}

seed() {
  reg_org a "$V"
  reg a "SELECT portal_rotate_api_key('$V', 'h-$OLD', '');" > /dev/null
}
write_a() { reg a "SELECT portal_rotate_api_key('$V', 'h-$NEW', 'd-$NEW');" > /dev/null; }
write_b() {
  sleep 1
  reg b "INSERT INTO vendor_api_key_digests (key_id, api_key_sha256, learnt_at)
         SELECT k.id, 'd-$OLD', $(now_s) FROM vendor_api_keys k JOIN vendors v ON v.id = k.vendor_id
          WHERE v.prefix = '$V' AND k.api_key_hash = 'h-$OLD'
         ON CONFLICT (key_id) DO NOTHING;
         UPDATE vendors SET bundle_downloaded_at = coalesce(bundle_downloaded_at, $(now_s)),
                            bundle_download_count = bundle_download_count + 1
          WHERE prefix = '$V';"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: orgs the old key opens" "$(accepted "$s" "$OLD")" 0
    expect_eq "$s: orgs the new key opens" "$(accepted "$s" "$NEW")" 1
    expect_eq "$s: bundle downloads" "$(reg "$s" "SELECT bundle_download_count FROM vendors WHERE prefix = '$V';")" 1
  done
}
