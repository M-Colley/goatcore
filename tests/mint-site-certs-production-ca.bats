#!/usr/bin/env bats
# On a goatnet that declares goatnet_rung: prod, mint-site-certs.sh signs
# nothing (GB-696): it signs only with a CA key in an age file, which is a
# development CA. On any other rung it hands the rung to cert-sign as
# GOATNET_RUNG, so the tool can refuse too.
#
# The script resolves REPO_ROOT from its own location, so each test copies it
# into a throwaway tree and swaps cert-sign and ca-init for stubs that record
# the GOATNET_RUNG they were given.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
SCRIPT="$REPO_ROOT/ops/scripts/mint-site-certs.sh"

setup() {
  command -v yq >/dev/null || skip "yq not installed"
  unset GOATNET_RUNG
  FAKE="$BATS_TEST_TMPDIR/repo"
  OUT="$BATS_TEST_TMPDIR/leaves"
  mkdir -p "$FAKE/ops/scripts" "$FAKE/ops/enrollment/manifests" "$FAKE/ops/enrollment/ca/meadow" \
    "$FAKE/ops/ansible/group_vars/meadow_hosts" "$FAKE/ops/ansible/group_vars/meadow_b_hosts" \
    "$BATS_TEST_TMPDIR/bin" "$BATS_TEST_TMPDIR/meadow-ca"
  cp "$SCRIPT" "$FAKE/ops/scripts/mint-site-certs.sh"
  : > "$BATS_TEST_TMPDIR/age.txt"
  : > "$FAKE/ops/enrollment/ca/meadow/root-cert.pem"; : > "$BATS_TEST_TMPDIR/meadow-ca/ca.key.age"
  for t in cert-sign ca-init; do
    printf '#!/usr/bin/env bash\necho "%s ran rung=${GOATNET_RUNG:-}" >> "%s/ran"\n' "$t" "$BATS_TEST_TMPDIR" > "$BATS_TEST_TMPDIR/bin/$t"
    chmod +x "$BATS_TEST_TMPDIR/bin/$t"
  done
  export CERT_SIGN="$BATS_TEST_TMPDIR/bin/cert-sign" PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  for s in meadow meadow-b; do
    cat > "$FAKE/ops/enrollment/manifests/$s-certs.yaml" <<EOF
site_id: $s
out_dir: $OUT/$s
ca:
  root_cert: ops/enrollment/ca/meadow/root-cert.pem
  root_key: $BATS_TEST_TMPDIR/meadow-ca/ca.key.age
  age_identity: $BATS_TEST_TMPDIR/age.txt
  ca_id: dev-meadow-ca
leaves:
  - name: router
    cn: goat-zenoh-router
EOF
  done
  printf 'site_id: meadow-b\ngoatnet_founder: false\njoin_founder_site: meadow\n' > "$FAKE/ops/ansible/group_vars/meadow_b_hosts/vars.yml"
}

# founder_rung <rung>: meadow, the founder, declares goatnet_rung <rung>.
founder_rung() {
  printf 'site_id: meadow\ngoatnet_founder: true\ngoatnet_rung: %s\n' "$1" > "$FAKE/ops/ansible/group_vars/meadow_hosts/vars.yml"
}

@test "a founder on prod is refused with GB-696 and no tool runs, a dry run included" {
  founder_rung prod
  for extra in "" --dry-run; do
    run "$FAKE/ops/scripts/mint-site-certs.sh" meadow $extra
    [ "$status" -ne 0 ]
    [[ "$output" == *"GB-696"* ]]
    [[ "$output" == *"dev-meadow-ca"* ]]
  done
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "a joiner that declares no rung takes its founder's prod and is refused" {
  founder_rung prod
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-696"* ]]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "GOATNET_RUNG that disagrees with the group_vars is refused" {
  founder_rung prod
  GOATNET_RUNG=dev run "$FAKE/ops/scripts/mint-site-certs.sh" meadow
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-696"* ]]
  [[ "$output" == *"goatnet_rung: prod"* ]]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "on dev the leaves are minted and cert-sign is handed the rung" {
  founder_rung dev
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b
  [ "$status" -eq 0 ]
  grep -qx "cert-sign ran rung=dev" "$BATS_TEST_TMPDIR/ran"
}

@test "a goatnet that declares no rung mints as before" {
  printf 'site_id: meadow\ngoatnet_founder: true\n' > "$FAKE/ops/ansible/group_vars/meadow_hosts/vars.yml"
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow
  [ "$status" -eq 0 ]
  grep -qx "cert-sign ran rung=" "$BATS_TEST_TMPDIR/ran"
}

@test "a rung outside the four is refused, a dry run included, and false is not read as none" {
  for bad in production false; do
    founder_rung "$bad"
    for extra in "" --dry-run; do
      run "$FAKE/ops/scripts/mint-site-certs.sh" meadow $extra
      [ "$status" -ne 0 ]
      [[ "$output" == *"GB-696"* ]]
      [[ "$output" == *"not one of dev, preprod, prod or lab"* ]]
    done
  done
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}

@test "a founder's group_vars that do not parse stop a joiner's run" {
  printf 'goatnet_rung: [unclosed\n' > "$FAKE/ops/ansible/group_vars/meadow_hosts/vars.yml"
  run "$FAKE/ops/scripts/mint-site-certs.sh" meadow-b
  [ "$status" -ne 0 ]
  [[ "$output" == *"cannot read"* ]]
  [ ! -e "$BATS_TEST_TMPDIR/ran" ]
}
