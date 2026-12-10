# shellcheck shell=bash
# ops/ci/reproduce/env.sh: the build environment shared by the release build of a
# Linux binary and its rebuild (ADR 1316, docs/design/reproducible-builds-checked.md §4).
# Source it from the crates/ directory of the checkout, just before the build command:
#
#   source ../ops/ci/reproduce/env.sh
#
# It refuses a checkout anywhere but /tmp/goatcore. Cargo hashes the absolute path of a
# path package outside the workspace root into symbol names, which no remapping
# undoes, so every build of a released binary runs from that one path.
#
# It sets RUSTFLAGS, CFLAGS and CXXFLAGS to map the checkout to /src and CARGO_HOME
# to /cargo in every compiled path. With GOAT_REPRODUCE_PLANT=cargo-home it leaves
# CARGO_HOME unmapped: the planted build, which the compare must refuse.
#
# Returns non-zero, having set nothing, when the checkout, the plant or the
# environment is wrong.

goat_reproduce_root=/tmp/goatcore

# goat_reproduce_flags CHECKOUT CARGO_HOME PLANT: export RUSTFLAGS, CFLAGS and
# CXXFLAGS for a build of CHECKOUT with CARGO_HOME. PLANT is empty or cargo-home.
goat_reproduce_flags() {
  local checkout=$1 cargo_home=$2 plant=$3 r c
  case "$plant" in
    '' | cargo-home) ;;
    *)
      echo "env.sh: GOAT_REPRODUCE_PLANT is '$plant'; it is empty or cargo-home" >&2
      return 1
      ;;
  esac
  r="--remap-path-prefix=$checkout=/src"
  c="-ffile-prefix-map=$checkout=/src"
  if [ "$plant" != cargo-home ]; then
    r="--remap-path-prefix=$cargo_home=/cargo $r"
    c="-ffile-prefix-map=$cargo_home=/cargo $c"
  fi
  export RUSTFLAGS="$r" CFLAGS="$c" CXXFLAGS="$c"
}

goat_reproduce_env() {
  local here checkout
  # cargo prefers it to RUSTFLAGS, so the remapping would not reach rustc.
  if [ -n "${CARGO_ENCODED_RUSTFLAGS:-}" ]; then
    echo "env.sh: CARGO_ENCODED_RUSTFLAGS is set; it would replace the RUSTFLAGS this script sets" >&2
    return 1
  fi
  if [ -n "${RUSTFLAGS:-}" ]; then
    echo "env.sh: RUSTFLAGS is already '$RUSTFLAGS'; this script owns it, so both builds pass the same flags" >&2
    return 1
  fi
  here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P) || return 1
  checkout=${here%/ops/ci/reproduce}
  if [ "$checkout" != "$goat_reproduce_root" ]; then
    echo "env.sh: the checkout is $checkout; a released binary builds only from $goat_reproduce_root (ADR 1316)" >&2
    return 1
  fi
  goat_reproduce_flags "$checkout" "${CARGO_HOME:-$HOME/.cargo}" "${GOAT_REPRODUCE_PLANT:-}" || return 1
  echo "env.sh: RUSTFLAGS=$RUSTFLAGS"
}

goat_reproduce_env
