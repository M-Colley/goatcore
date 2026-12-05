#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# In an assembled tree, ansible-preflight.sh reads the operator's secret
# references from the overlay checkout that .goat-assembled names. assemble.sh
# writes that name as overlay_path=; the wrapper read only overlay_dir=, found
# nothing, and loaded no reference. The function is loaded out of the real
# script so the test cannot drift.

setup() {
  SCRIPT="$BATS_TEST_DIRNAME/../ops/scripts/ansible-preflight.sh"
  FN="$BATS_TEST_TMPDIR/fn.sh"
  sed -n '/^goat_assembled_overlay_dir() {/,/^}/p' "$SCRIPT" > "$FN"
  [ -s "$FN" ]
  M="$BATS_TEST_TMPDIR/.goat-assembled"
}

read_dir() {
  run env -i PATH="$PATH" "$@" bash -c '. "$1"; goat_assembled_overlay_dir "$2"' _ "$FN" "$M"
}

@test "the wrapper takes the overlay from this function" {
  run grep -c 'OVERLAY_DIR="$(goat_assembled_overlay_dir "$REPO_ROOT/.goat-assembled")"' "$SCRIPT"
  [ "$output" = 1 ]
}

@test "overlay_path, as assemble.sh writes it, names the overlay" {
  printf 'goatcore_ref=abc\noverlay_commit=def\noverlay_path=/o/overlay\n' > "$M"
  read_dir
  [ "$status" -eq 0 ]
  [ "$output" = /o/overlay ]
}

@test "an older marker's overlay_dir still names it" {
  printf 'goatcore_ref=abc\noverlay_dir=/d/overlay\n' > "$M"
  read_dir
  [ "$output" = /d/overlay ]
}

@test "overlay_path wins over overlay_dir and over GOAT_OVERLAY_DIR" {
  printf 'overlay_dir=/d\noverlay_path=/p\n' > "$M"
  read_dir GOAT_OVERLAY_DIR=/env
  [ "$output" = /p ]
}

@test "a marker naming neither falls back to GOAT_OVERLAY_DIR" {
  printf 'goatcore_ref=abc\n' > "$M"
  read_dir GOAT_OVERLAY_DIR=/env
  [ "$output" = /env ]
}
