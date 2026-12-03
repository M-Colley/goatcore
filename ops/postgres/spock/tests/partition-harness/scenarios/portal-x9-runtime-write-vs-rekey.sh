# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P34, P35. Rule X9: a runtime write to a row that also holds an admin
# decision.
# Pass beyond the common conditions (inventory §10, "Rekey survives B's runtime
# writes"): an org whose key has no digest yet; while cut off, A rotates the
# key, and at B a caller authenticates with the old key (the digest backfill)
# and downloads the org bundle (the download count); after heal the old key is
# accepted at neither site and the new key at both.
#
# Driven by: SQL in the shape of the registry's UpdateVendorAPIKey at A, and
# SetVendorAPIKeySHA256 and RecordBundleDownload at B
# (ops/goat-zenoh-portal/internal/registry/registry.go). The portal's own
# handlers are not exercised. A key is accepted when an org's api_key_sha256 is
# its digest, or, with no digest yet, when api_key_hash is its hash, as
# resolvePrincipal looks it up.

V="h$(xid | cut -c1-9)"
OLD="$(xid)$(xid)"
NEW="$(xid)$(xid)"
# Only B logs the conflict: A applies B's later row as it arrives.
EXPECT="b portal_registry resolution vendors update_update:keep_local 1"

accepted() { # accepted <site> <key>  -> orgs that key opens at that site
  reg "$1" "SELECT count(*) FROM vendors WHERE api_key_sha256 = 'd-$2'
                                            OR (api_key_sha256 = '' AND api_key_hash = 'h-$2');"
}

seed() {
  reg_org a "$V"
  reg a "UPDATE vendors SET api_key_hash = 'h-$OLD', api_key_sha256 = '' WHERE prefix = '$V';"
}
write_a() { reg a "UPDATE vendors SET api_key_hash = 'h-$NEW', api_key_sha256 = 'd-$NEW' WHERE prefix = '$V';"; }
write_b() {
  sleep 1
  reg b "UPDATE vendors SET api_key_sha256 = 'd-$OLD' WHERE prefix = '$V' AND api_key_sha256 = '';
         UPDATE vendors SET bundle_downloaded_at = coalesce(bundle_downloaded_at, $(now_s)),
                            bundle_download_count = bundle_download_count + 1
          WHERE prefix = '$V';"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: orgs the old key opens" "$(accepted "$s" "$OLD")" 0
    expect_eq "$s: orgs the new key opens" "$(accepted "$s" "$NEW")" 1
  done
}
