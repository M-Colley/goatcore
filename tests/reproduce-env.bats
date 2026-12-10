#!/usr/bin/env bats
# ops/ci/reproduce/: the environment a released Linux binary builds in, and the
# compare of two builds (ADR 1316, docs/design/reproducible-builds-checked.md §4).

setup() {
  REPO="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  ENV_SH="$REPO/ops/ci/reproduce/env.sh"
  COMPARE="$REPO/ops/ci/reproduce/compare.sh"
  # A copy of the scripts in a checkout that is not /tmp/goatcore.
  ELSEWHERE="$BATS_TEST_TMPDIR/elsewhere"
  mkdir -p "$ELSEWHERE/ops/ci/reproduce"
  cp "$ENV_SH" "$ELSEWHERE/ops/ci/reproduce/env.sh"
  unset RUSTFLAGS CFLAGS CXXFLAGS CARGO_ENCODED_RUSTFLAGS GOAT_REPRODUCE_PLANT
}

@test "env.sh refuses a checkout other than /tmp/goatcore and sets no flags" {
  # The flags are printed after the refusal too, so one exported before the check shows.
  run bash -c 'source "$1"; rc=$?; echo "RUSTFLAGS=${RUSTFLAGS:-}"; exit "$rc"' _ "$ELSEWHERE/ops/ci/reproduce/env.sh"
  [ "$status" -ne 0 ]
  [[ "$output" == *"builds only from /tmp/goatcore"* ]]
  [ "${lines[${#lines[@]}-1]}" = "RUSTFLAGS=" ]
}

@test "env.sh refuses RUSTFLAGS already set: both builds must pass the same flags" {
  run env RUSTFLAGS=-Copt-level=1 bash -c 'source "$1"' _ "$ELSEWHERE/ops/ci/reproduce/env.sh"
  [ "$status" -ne 0 ]
  [[ "$output" == *"RUSTFLAGS is already"* ]]
}

@test "env.sh refuses CARGO_ENCODED_RUSTFLAGS, which cargo prefers to RUSTFLAGS" {
  run env CARGO_ENCODED_RUSTFLAGS=-Copt-level=1 bash -c 'source "$1"' _ "$ELSEWHERE/ops/ci/reproduce/env.sh"
  [ "$status" -ne 0 ]
  [[ "$output" == *"CARGO_ENCODED_RUSTFLAGS is set"* ]]
}

@test "the flags map the checkout to /src and CARGO_HOME to /cargo, for rustc and the C compiler" {
  run bash -c 'source "$1" 2>/dev/null; goat_reproduce_flags /tmp/goatcore /home/runner/.cargo "" && printf "%s\n%s\n%s\n" "$RUSTFLAGS" "$CFLAGS" "$CXXFLAGS"' _ "$ENV_SH"
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "--remap-path-prefix=/home/runner/.cargo=/cargo --remap-path-prefix=/tmp/goatcore=/src" ]
  [ "${lines[1]}" = "-ffile-prefix-map=/home/runner/.cargo=/cargo -ffile-prefix-map=/tmp/goatcore=/src" ]
  [ "${lines[2]}" = "${lines[1]}" ]
}

@test "the planted build leaves CARGO_HOME unmapped and still maps the checkout" {
  run bash -c 'source "$1" 2>/dev/null; goat_reproduce_flags /tmp/goatcore /tmp/reproduce-cargo cargo-home && printf "%s\n%s\n" "$RUSTFLAGS" "$CFLAGS"' _ "$ENV_SH"
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "--remap-path-prefix=/tmp/goatcore=/src" ]
  [ "${lines[1]}" = "-ffile-prefix-map=/tmp/goatcore=/src" ]
}

@test "an unknown plant is refused" {
  run bash -c 'source "$1" 2>/dev/null; goat_reproduce_flags /tmp/goatcore /tmp/c target-dir' _ "$ENV_SH"
  [ "$status" -ne 0 ]
  [[ "$output" == *"empty or cargo-home"* ]]
}

@test "compare.sh: the same bytes exit 0" {
  cp "$(type -P true)" "$BATS_TEST_TMPDIR/a"
  cp "$BATS_TEST_TMPDIR/a" "$BATS_TEST_TMPDIR/b"
  run bash "$COMPARE" "$BATS_TEST_TMPDIR/a" "$BATS_TEST_TMPDIR/b"
  [ "$status" -eq 0 ]
  [[ "$output" == *"same bytes"* ]]
}

@test "compare.sh: different bytes exit 1 with the section table and the differing strings" {
  cp "$(type -P true)" "$BATS_TEST_TMPDIR/a"
  cp "$BATS_TEST_TMPDIR/a" "$BATS_TEST_TMPDIR/b"
  objcopy --add-section .planted=<(printf '/tmp/reproduce-cargo/registry/src/planted\n') "$BATS_TEST_TMPDIR/b" 2>/dev/null ||
    { printf 'x' > "$BATS_TEST_TMPDIR/s"; objcopy --add-section ".planted=$BATS_TEST_TMPDIR/s" "$BATS_TEST_TMPDIR/b"; }
  run bash "$COMPARE" "$BATS_TEST_TMPDIR/a" "$BATS_TEST_TMPDIR/b"
  [ "$status" -eq 1 ]
  [[ "$output" == *"did not reproduce"* ]]
  [[ "$output" == *'| `.text` |'*'| yes |'* ]]
  [[ "$output" == *'| `.planted` | ? |'* ]]
}

@test "compare.sh: a missing file exits 2" {
  run bash "$COMPARE" "$BATS_TEST_TMPDIR/none" "$BATS_TEST_TMPDIR/none"
  [ "$status" -eq 2 ]
}

# The rebuild must use the release build's tools, or a mismatch says nothing about
# the released bytes.
@test "_reproduce-binary.yml pins the same toolchain as _release-binary.yml's build job" {
  pins() {
    grep -E "ZIGLANG_VERSION: |CARGO_ZIGBUILD_VERSION: |CARGO_AUDITABLE_VERSION: |uses: dtolnay/rust-toolchain@|uses: actions/setup-python@|python-version: " "$1" |
      sed 's/^ *//; s/^- //; s/^uses: //' | sort -u
  }
  release=$(pins "$REPO/.github/workflows/_release-binary.yml")
  rebuild=$(pins "$REPO/.github/workflows/_reproduce-binary.yml")
  [ -n "$rebuild" ]
  [ "$(printf '%s\n' "$rebuild" | wc -l)" -eq 6 ]
  [ "$release" = "$rebuild" ]
}
