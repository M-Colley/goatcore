#!/usr/bin/env bats
# A joining site's leaves are signed by its founder's CA (GB-588).
#
# The plays read a joiner's CA root at ops/enrollment/ca/<join_founder_site>/root-cert.pem
# (mesh-enroll-host.yml, goat-coredns.yml), so mint-site-certs.sh refuses a
# joiner's manifest that names another root, and never mints a CA for a joiner:
# a second CA's leaves are not trusted by the founder.
#
# The script resolves REPO_ROOT from its own location, so each test copies it
# into a throwaway tree and swaps cert-sign and ca-init for stubs.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
SCRIPT="$REPO_ROOT/ops/scripts/mint-site-certs.sh"

setup() {
  command -v yq >/dev/null || skip "yq not installed"
  FAKE="$BATS_TEST_TMPDIR/repo"
  OUT="$BATS_TEST_TMPDIR/leaves"
  mkdir -p "$FAKE/ops/scripts" "$FAKE/ops/enrollment/manifests" "$FAKE/ops/ansible/group_vars/meadow_b_hosts" "$BATS_TEST_TMPDIR/bin"
  cp "$SCRIPT" "$FAKE/ops/scripts/mint-site-certs.sh"
  : > "$BATS_TEST_TMPDIR/age.txt"
  printf 'site_id: meadow-b\ngoatnet_founder: false\njoin_founder_site: meadow\n' > "$FAKE/ops/ansible/group_vars/meadow_b_hosts/vars.yml"
  for t in cert-sign ca-init; do
    printf '#!/usr/bin/env bash\necho "%s ran" >> "%s/ran"\n' "$t" "$BATS_TEST_TMPDIR" > "$BATS_TEST_TMPDIR/bin/$t"
    chmod +x "$BATS_TEST_TMPDIR/bin/$t"
  done
  export CERT_SIGN="$BATS_TEST_TMPDIR/bin/cert-sign" PATH="$BATS_TEST_TMPDIR/bin:$PATH"
}

# joiner_manifest <ca site>: meadow-b's manifest, its ca block naming <ca site>'s CA.
joiner_manifest() {
  cat > "$FAKE/ops/enrollment/manifests/meadow-b-certs.yaml" <<EOF
site_id: meadow-b
out_dir: $OUT
ca:
  root_cert: ops/enrollment/ca/$1/root-cert.pem
  root_key: $BATS_TEST_TMPDIR/$1-ca/ca.key.age
  age_identity: $BATS_TEST_TMPDIR/age.txt
  ca_id: dev-$1-ca
leaves:
  - name: router
    cn: goat-zenoh-router
EOF
}

founder_ca() {
  mkdir -p "$FAKE/ops/enrollment/ca/meadow" "$BATS_TEST_TMPDIR/meadow-ca"
  : > "$FAKE/ops/enrollment/ca/meadow/root-cert.pem"; : > "$BATS_TEST_TMPDIR/meadow-ca/ca.key.age"
}

@test "a joiner's manifest naming its own CA is refused with GB-588, naming the founder's root" {
  joiner_manifest meadow-b
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-588"* ]]
  [[ "$output" == *"ops/enrollment/ca/meadow/root-cert.pem"* ]]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "--mint-ca-if-missing never mints a CA for a joiner, even one whose manifest names its own" {
  joiner_manifest meadow-b
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b --mint-ca-if-missing
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-588"* ]]
  [ ! -e "$FAKE/ops/enrollment/ca/meadow-b" ]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "--mint-ca-if-missing with the founder's CA not there yet is refused, not minted" {
  joiner_manifest meadow
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b --mint-ca-if-missing
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-588"* ]]
  [[ "$output" == *"ops/enrollment/ca/meadow/root-cert.pem"* ]]
  [ ! -e "$FAKE/ops/enrollment/ca/meadow" ]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "a joiner's manifest naming the founder's CA mints its leaves with it" {
  joiner_manifest meadow
  founder_ca
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b --mint-ca-if-missing
  [ "$status" -eq 0 ]
  [[ "$output" == *"CA present"* ]]
  grep -qx "cert-sign ran" "$BATS_TEST_TMPDIR/ran"
  ! grep -q "ca-init ran" "$BATS_TEST_TMPDIR/ran"
}
