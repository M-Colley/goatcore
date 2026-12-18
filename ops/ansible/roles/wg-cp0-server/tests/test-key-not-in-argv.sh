#!/usr/bin/env bash
# The relay's wg-cp0 private key is never part of a command line.
#
# A command line is in the process list (ps, /proc/<pid>/cmdline) for any
# local account to read while the command runs; no_log hides task output only.
#
# Part 1 (bash + awk, runs anywhere) reads the role's tasks and pass 1A of
# wg-cp0-bootstrap.yml: a variable that holds the private key may appear only
# as a set_fact value or as a command's `stdin:`.
#
# Part 2 (needs ansible-playbook) runs the role's key tasks with stub `wg` and
# `aws` commands that record their own command line and the command line of
# every ancestor process, in local_file mode and in aws_secrets_manager mode
# (secret present, secret missing, call refused), and checks that the key is
# in none of them, in no task output and in no leftover file.

set -euo pipefail
cd "$(dirname "$0")"

ROLE_TASKS="../tasks/relay-key.yml"
BOOTSTRAP="../../../wg-cp0-bootstrap.yml"
fail=0
bad() { echo "  FAIL  $*" >&2; fail=$((fail + 1)); }
ok() { echo "  PASS  $*"; }

# --- part 1: static ---------------------------------------------------------

# Names that hold the private key's bytes.
KEYVAR='wg_cp0_privkey_b64|wg_cp0_privkey_read|wg_cp0_priv_read'

static_scan() { # <label> <text on stdin>
  local label="$1" hits
  hits="$(awk -v keyvar="$KEYVAR" '
    /^[[:space:]]*#/ { next }
    $0 ~ keyvar {
      line = $0
      sub(/^[[:space:]]+/, "", line)
      if (line ~ /^register:[[:space:]]/) next
      if (line ~ /^wg_cp0_privkey_b64:[[:space:]]/) next
      if (line ~ /^stdin:[[:space:]]/) next
      print NR ": " line
    }' )"
  if [[ -n "$hits" ]]; then
    bad "$label: the private key is templated outside set_fact and stdin:"
    echo "$hits" >&2
  else
    ok "$label: the private key is only a set_fact value or a command's stdin"
  fi
}

static_scan "roles/wg-cp0-server/tasks/relay-key.yml" < "$ROLE_TASKS"
if grep -q 'import_tasks: relay-key.yml' ../tasks/main.yml && ! grep -Eq "$KEYVAR" <(grep -v '^[[:space:]]*#' ../tasks/main.yml); then
  ok "roles/wg-cp0-server/tasks/main.yml imports relay-key.yml and handles the key nowhere else"
else
  bad "roles/wg-cp0-server/tasks/main.yml does not import relay-key.yml, or handles the key itself"
fi

pass_1a="$(awk '/^- name: "wg-cp0 pass 1A/ { on = 1 } /^- name: "wg-cp0 pass 1B/ { on = 0 } on' "$BOOTSTRAP")"
if [[ -z "$pass_1a" ]]; then
  bad "wg-cp0-bootstrap.yml: pass 1A not found"
else
  static_scan "wg-cp0-bootstrap.yml pass 1A" <<<"$pass_1a"
  if grep -q 'wg pubkey < /etc/wireguard/wg-cp0-priv.key' <<<"$pass_1a"; then
    ok "wg-cp0-bootstrap.yml pass 1A derives the public key from the key file on the relay"
  else
    bad "wg-cp0-bootstrap.yml pass 1A does not derive the public key from the key file"
  fi
fi

if grep -Eq "lookup\('pipe'" "$ROLE_TASKS"; then
  bad "roles/wg-cp0-server/tasks/relay-key.yml runs a controller-side pipe lookup"
else
  ok "roles/wg-cp0-server/tasks/relay-key.yml runs no controller-side pipe lookup"
fi

# --- part 2: run the key tasks ----------------------------------------------

if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "[wg-cp0-server/test-key-not-in-argv] SKIP run of the key tasks (ansible-playbook not on PATH)"
  [[ "$fail" -eq 0 ]] || exit 1
  echo "[wg-cp0-server/test-key-not-in-argv] PASS (static part only)"
  exit 0
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STUB="$WORK/stub"
mkdir -p "$STUB/bin"

# A fresh synthetic key and public key per run; neither is a real WireGuard key.
head -c 32 /dev/urandom | base64 | tr -d '\n' > "$STUB/key"
PUB="$(head -c 32 /dev/urandom | base64 | tr -d '\n' | cut -c1-42)A="
printf '%s' "$PUB" > "$STUB/pub"
KEY="$(cat "$STUB/key")"

# Both stubs append their command line, and every ancestor's, to argv.log.
cat > "$STUB/record.sh" <<'STUBEOF'
record() {
  local pid=$$ n=0
  printf 'self: %s %s\n' "$0" "$*" >> "$STUB_DIR/argv.log"
  while [ "$pid" -gt 1 ] && [ "$n" -lt 40 ]; do
    ps -o args= -p "$pid" >> "$STUB_DIR/argv.log" 2>/dev/null || true
    pid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')"
    [ -n "$pid" ] || break
    n=$((n + 1))
  done
}
STUBEOF

cat > "$STUB/bin/wg" <<'STUBEOF'
#!/usr/bin/env bash
. "$STUB_DIR/record.sh"
record "$@"
case "${1:-}" in
  genkey) cat "$STUB_DIR/key"; echo ;;
  pubkey)
    in="$(cat)"
    if [ "$in" = "$(cat "$STUB_DIR/key")" ]; then cat "$STUB_DIR/pub"; echo
    else echo "wg: Key is not the correct length or format" >&2; exit 1; fi ;;
  *) exit 2 ;;
esac
STUBEOF

cat > "$STUB/bin/aws" <<'STUBEOF'
#!/usr/bin/env bash
. "$STUB_DIR/record.sh"
record "$@"
op="${2:-}"
printf '%s\n' "$op" >> "$STUB_DIR/aws-ops"
src=""; id=""
while [ $# -gt 0 ]; do
  case "$1" in
    --secret-string) src="$2"; shift ;;
    --secret-id|--name) id="$2"; shift ;;
  esac
  shift
done
printf '%s\n' "$id" >> "$STUB_DIR/aws-ids"
[ "$src" = "file:///dev/stdin" ] || { echo "stub aws: --secret-string is not file:///dev/stdin" >&2; exit 3; }
mode="$(cat "$STUB_DIR/aws-mode")"
if [ "$mode" = refused ]; then
  echo "An error occurred (AccessDeniedException) when calling the PutSecretValue operation" >&2; exit 254
fi
if [ "$mode" = missing ] && [ "$op" = put-secret-value ]; then
  echo "An error occurred (ResourceNotFoundException) when calling the PutSecretValue operation" >&2; exit 254
fi
cat > "$STUB_DIR/aws-stdin.$op"
STUBEOF
chmod +x "$STUB/bin/wg" "$STUB/bin/aws"

run_case() { # <case> <storage> <aws-mode> <keyfile: absent|present>
  local name="$1" storage="$2" mode="$3" keyfile="$4" dir="$WORK/$1" rc=0
  mkdir -p "$dir/tmp"
  : > "$STUB/argv.log"; : > "$STUB/aws-ops"; : > "$STUB/aws-ids"
  rm -f "$STUB"/aws-stdin.*
  printf '%s' "$mode" > "$STUB/aws-mode"
  if [[ "$keyfile" == present ]]; then (umask 077; printf '%s\n' "$KEY" > "$dir/wg-cp0-priv.key"); fi
  STUB_DIR="$STUB" PATH="$STUB/bin:$PATH" \
    ANSIBLE_LOCAL_TEMP="$dir/tmp/local" ANSIBLE_REMOTE_TEMP="$dir/tmp/remote" \
    ANSIBLE_HOME="$dir/tmp/home" ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=0 \
    ansible-playbook -v -i 'relay-zagros-a,' -c local key-playbook.yml \
      -e "ansible_python_interpreter=$(command -v python3)" \
      -e "wg_cp0_local_secret_path=$dir/wg-cp0-priv.key" \
      -e "wg_cp0_secret_storage=$storage" \
      -e "wg_cp0_test_pubkey_out=$dir/pubkey.out" \
      -e "aws_region=eu-central-1" > "$dir/play.log" 2>&1 || rc=$?
  echo "$rc" > "$dir/rc"
  cp "$STUB/argv.log" "$dir/argv.log"; cp "$STUB/aws-ops" "$dir/aws-ops"; cp "$STUB/aws-ids" "$dir/aws-ids"
  for f in "$STUB"/aws-stdin.*; do [[ -e "$f" ]] && mv "$f" "$dir/"; done

  # The key in no command line, no task output, no leftover file.
  if grep -qF -- "$KEY" "$dir/argv.log"; then bad "$name: the key is in a command line"; else ok "$name: the key is in no command line"; fi
  if [[ -s "$dir/argv.log" ]]; then ok "$name: the stubs recorded command lines"; else bad "$name: the stubs recorded nothing"; fi
  if grep -qF -- "$KEY" "$dir/play.log"; then bad "$name: the key is in the play output"; else ok "$name: the key is not in the play output"; fi
  local left
  left="$(grep -rlF -- "$KEY" "$dir" | grep -v -e "^$dir/wg-cp0-priv.key\$" -e "^$dir/aws-stdin\." || true)"
  if [[ -n "$left" ]]; then bad "$name: the key is left in: $left"; else ok "$name: the key is in no leftover file"; fi
}

expect_rc() { local name="$1" want="$2" got; got="$(cat "$WORK/$name/rc")"
  if [[ "$want" == 0 && "$got" == 0 ]] || [[ "$want" != 0 && "$got" != 0 ]]; then ok "$name: play exit $got"
  else bad "$name: play exit $got"; sed 's/^/      /' "$WORK/$name/play.log" >&2; fi; }
expect_pub() { local name="$1"
  if [[ "$(cat "$WORK/$name/pubkey.out" 2>/dev/null)" == "$PUB" ]]; then ok "$name: the public key is the one wg pubkey returned"
  else bad "$name: wrong or missing public key"; fi; }
expect_ops() { local name="$1" want="$2" got; got="$(tr '\n' ' ' < "$WORK/$name/aws-ops" | sed 's/ $//')"
  if [[ "$got" == "$want" ]]; then ok "$name: aws calls: ${want:-none}"; else bad "$name: aws calls were '$got', expected '$want'"; fi; }
expect_stored() { local name="$1" op="$2"
  if [[ "$(cat "$WORK/$name/aws-stdin.$op" 2>/dev/null)" == "$KEY" ]] \
     && [[ "$(wc -c < "$WORK/$name/aws-stdin.$op" | tr -d ' ')" == "${#KEY}" ]]; then
    ok "$name: $op received the key on standard input, no trailing newline"
  else bad "$name: $op did not receive exactly the key on standard input"; fi
  if grep -qx 'goat-relay-zagros-a-wg-cp0-priv' "$WORK/$name/aws-ids"; then ok "$name: $op names the relay's secret"
  else bad "$name: $op named the wrong secret"; fi; }

echo "[wg-cp0-server/test-key-not-in-argv] run of the key tasks"

run_case local-first local_file ok absent
expect_rc local-first 0; expect_pub local-first; expect_ops local-first ""
mode="$(ls -l "$WORK/local-first/wg-cp0-priv.key" | cut -c1-10)"
if [[ "$mode" == "-rw-------" ]]; then ok "local-first: the key file is mode 0600"; else bad "local-first: the key file is $mode"; fi

run_case local-rerun local_file ok present
expect_rc local-rerun 0; expect_pub local-rerun; expect_ops local-rerun ""

run_case aws-present aws_secrets_manager ok present
expect_rc aws-present 0; expect_pub aws-present; expect_ops aws-present "put-secret-value"
expect_stored aws-present put-secret-value

run_case aws-missing aws_secrets_manager missing absent
expect_rc aws-missing 0; expect_pub aws-missing; expect_ops aws-missing "put-secret-value create-secret"
expect_stored aws-missing create-secret

run_case aws-refused aws_secrets_manager refused present
expect_rc aws-refused 1; expect_ops aws-refused "put-secret-value"

# A key file that does not hold a key is refused, not passed on.
mkdir -p "$WORK/bad-key"; (umask 077; echo "not-a-key" > "$WORK/bad-key/wg-cp0-priv.key")
KEY_SAVED="$KEY"; KEY="not-a-key-never-matches-$RANDOM"
run_case bad-key local_file ok keep
KEY="$KEY_SAVED"
expect_rc bad-key 1
if [[ -e "$WORK/bad-key/pubkey.out" ]]; then bad "bad-key: a public key was produced"; else ok "bad-key: no public key produced"; fi

if [[ "$fail" -ne 0 ]]; then
  echo "[wg-cp0-server/test-key-not-in-argv] FAIL ($fail)" >&2
  exit 1
fi
echo "[wg-cp0-server/test-key-not-in-argv] PASS"
