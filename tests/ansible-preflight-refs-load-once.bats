#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# ansible-preflight.sh, run from a worktree without .envrc.local.d, loads the
# master worktree's reference files. It then re-enters itself through
# with-secrets. Each reference file is read once per run, whatever the store:
# under GOAT_SECRET_STORE=env nothing resolves a reference, and a re-entry that
# read the files again would see its own references, export them again and
# re-enter again.
#
# Loads are counted by a python3 shim that logs every call given a .refs path
# (the script validates each file with python3) and stops a runaway loop after
# a few calls.

setup() {
  SRC="$BATS_TEST_DIRNAME/.."
  MASTER="$BATS_TEST_TMPDIR/master"
  WT="$BATS_TEST_TMPDIR/wt"
  LOG="$BATS_TEST_TMPDIR/loads.log"
  SHIM="$BATS_TEST_TMPDIR/shim"
  mkdir -p "$MASTER/ops/scripts/lib" "$MASTER/ops/secrets" "$SHIM"
  cp "$SRC/ops/scripts/ansible-preflight.sh" "$SRC/ops/scripts/with-secrets" "$MASTER/ops/scripts/"
  cp "$SRC/ops/scripts/lib/keep-awake.sh" "$MASTER/ops/scripts/lib/"
  cp "$SRC/ops/secrets/posture.py" "$MASTER/ops/secrets/"
  git -C "$MASTER" init -q
  git -C "$MASTER" add -A
  git -C "$MASTER" -c user.name=t -c user.email=t@example.org -c commit.gpgsign=false commit -qm fixture
  git -C "$MASTER" worktree add -q "$WT"
  mkdir -p "$MASTER/.envrc.local.d"
  printf 'SITE_TOKEN=op://zagros/site/token\n' > "$MASTER/.envrc.local.d/site.refs"
  printf 'MESH_KEY=op://zagros/mesh/key\n' > "$MASTER/.envrc.local.d/mesh.refs"

  real_py="$(command -v python3)"
  cat > "$SHIM/python3" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do
  case "\$a" in *.refs) echo "\$(basename "\$a")" >> "$LOG" ;; esac
done
[ "\$(cat "$LOG" 2>/dev/null | wc -l)" -le 8 ] || exit 1
exec "$real_py" "\$@"
EOF
  chmod +x "$SHIM/python3"
  : > "$LOG"
}

run_preflight() {
  run env -u GOAT_SECRETS_RESOLVED -u SITE_TOKEN -u MESH_KEY -u GOAT_REFERENCES_ONLY \
    PATH="$SHIM:$PATH" GOAT_NO_CAFFEINATE=1 "$@" \
    bash "$WT/ops/scripts/ansible-preflight.sh" site.yml
}

@test "GOAT_SECRET_STORE=env: each reference file is loaded once" {
  run_preflight GOAT_SECRET_STORE=env
  [ "$(grep -cx site.refs "$LOG")" -eq 1 ]
  [ "$(grep -cx mesh.refs "$LOG")" -eq 1 ]
}

@test "GOAT_SECRET_STORE=env: the unresolved references are then refused by name" {
  run_preflight GOAT_SECRET_STORE=env
  [ "$status" -eq 2 ]
  [[ "$output" == *GB-368* ]]
  [[ "$output" == *SITE_TOKEN* ]]
  [[ "$output" == *MESH_KEY* ]]
  [[ "$output" != *zagros/site/token* ]]
}

@test "the master worktree's files are announced once" {
  run_preflight GOAT_SECRET_STORE=env
  [ "$(printf '%s\n' "$output" | grep -c 'loaded operator secrets from the master worktree')" -eq 1 ]
}
