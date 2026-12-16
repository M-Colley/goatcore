#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# docker-credential-goat, the Docker credential helper the docker-engine role
# installs: it serves the registry read token held in RAM and never stores one.

setup() {
  HELPER="$BATS_TEST_DIRNAME/../ops/ansible/roles/docker-engine/files/docker-credential-goat"
  export GOAT_REGISTRY_DIR="$BATS_TEST_TMPDIR/registry"
  mkdir -p "$GOAT_REGISTRY_DIR"
  printf 'goat-deploy\nghs_t0ken\n' > "$GOAT_REGISTRY_DIR/ghcr.io"
}

@test "get serves the held token for the registry docker names" {
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 0 ]
  [ "$output" = '{"ServerURL":"ghcr.io","Username":"goat-deploy","Secret":"ghs_t0ken"}' ]
}

@test "get reads a registry named with a scheme or a path as the registry" {
  run sh -c "printf 'https://ghcr.io/v2/' | '$HELPER' get"
  [ "$status" -eq 0 ]
  [[ "$output" == *'"Secret":"ghs_t0ken"'* ]]
}

@test "get for a registry with no token says so in the words docker reads as none" {
  run sh -c "printf 'registry.example.org' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [ "$output" = "credentials not found in native keychain" ]
}

@test "an empty token is no credential" {
  printf 'goat-deploy\n\n' > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [ "$output" = "credentials not found in native keychain" ]
}

@test "a name that would leave the token directory is refused" {
  for name in ../etc '.hidden' 'a b' ''; do
    run sh -c "printf '%s' '$name' | '$HELPER' get"
    [ "$status" -eq 1 ]
    [[ "$output" == *"not a registry name"* ]]
  done
}

@test "a file holding a character that would break the JSON answer is refused" {
  printf 'goat-deploy\nab"c\n' > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [[ "$output" != *'ab"c'* ]]
}

@test "a minted token is served until a minute before it expires, then not at all" {
  printf 'goat-deploy\nghs_t0ken\n%s\n' "$(( $(date +%s) + 600 ))" > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 0 ]
  [[ "$output" == *'"Secret":"ghs_t0ken"'* ]]
  printf 'goat-deploy\nghs_t0ken\n%s\n' "$(( $(date +%s) + 30 ))" > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [ "$output" = "credentials not found in native keychain" ]
  printf 'goat-deploy\nghs_t0ken\n%s\n' "$(( $(date +%s) - 3600 ))" > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [ "$output" = "credentials not found in native keychain" ]
}

@test "an expiry that is not a number is no credential" {
  printf 'goat-deploy\nghs_t0ken\nsoon\n' > "$GOAT_REGISTRY_DIR/ghcr.io"
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 1 ]
  [[ "$output" != *ghs_t0ken* ]]
}

@test "a token with no expiry line (GHCR_READ_TOKEN) is served" {
  run sh -c "printf 'ghcr.io' | '$HELPER' get"
  [ "$status" -eq 0 ]
  [[ "$output" == *'"Secret":"ghs_t0ken"'* ]]
}

@test "store is refused, so docker login cannot write a credential" {
  run sh -c "printf '{\"ServerURL\":\"ghcr.io\",\"Username\":\"u\",\"Secret\":\"pat\"}' | '$HELPER' store"
  [ "$status" -eq 1 ]
  [[ "$output" == *"store refused"* ]]
  [ "$(sed -n 2p "$GOAT_REGISTRY_DIR/ghcr.io")" = "ghs_t0ken" ]
}

@test "erase removes the registry's token and list names what is held" {
  run "$HELPER" list
  [ "$output" = '{"ghcr.io":"goat-deploy"}' ]
  run sh -c "printf 'ghcr.io' | '$HELPER' erase"
  [ "$status" -eq 0 ]
  [ ! -e "$GOAT_REGISTRY_DIR/ghcr.io" ]
  run "$HELPER" list
  [ "$output" = '{}' ]
}
