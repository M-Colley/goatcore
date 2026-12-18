#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# ops/ci/check-no-catchall-subscription.sh — a subscribe key whose value holds an
# item that begins with `**` or `*/`, in a role default, a role template or a
# service config, carries `catch-all: <reason>`.
#
# A catch-all subscription pulls every sample its router can be sent. ADR 1365
# decides that declarations on a catch-all stay at their own site (designed, not
# built: today a catch-all declaration reaches every other router and pulls from
# every site). Either way a catch-all is a decision, so each one says why; the
# check stops one being copied as an easy way to "get everything".
#
# What it reads: role defaults, vars and templates, group_vars, files named
# *.env, *env.j2 or *.env.example, and the .json5, .toml and compose .yml files
# under ops/. A setting counts as a subscribe key when its name contains
# subscribe, subscriber, subscription, watch or listen, or `sub` as one word of
# the name (case does not matter). Forms read:
#   key: "**"            key = "**"         export KEY="**"     KEY=**
#   - KEY=**             (compose environment list)
#   key: ["acme/**", "*/x/**"]               KEY=acme/**,**      (list items)
#   key:                 then  - "**"        (YAML block list)
#   KEY: "${KEY:-**}"    KEY={{ v | default('**') }}             (defaults)
# It fails unless `catch-all: <reason>` is on the line, or on the comment line
# directly above it (# or //), which is the form for env files: docker
# --env-file and systemd EnvironmentFile= do not strip a trailing comment.
#
# Usage:  ops/ci/check-no-catchall-subscription.sh [--self-test] [FILE...]
#         With no FILE, every tracked file of the kinds above.
# Exit:   0 clean · 1 a catch-all without a reason · 2 usage error or a named file missing
set -euo pipefail

# a setting name that names a subscription (matched against the name alone, lower case)
NAME='(subscri|watch|listen|(^|[_.-])sub([_.-]|$))'
# an item of a value that begins with ** or */: at the start of the value, or
# after [ , ( or :- (a list, a Jinja default('...'), a compose ${X:-...}), quoted or not
ITEM="(^|[[,(]|:-)[[:space:]]*[\"']?(\\*\\*|\\*/)"

scan() {  # files as arguments -> violations on stdout, one per line
  local f
  for f in "$@"; do
    [ -f "$f" ] || continue
    # the regexes go in through the environment: awk -v would read their backslashes as escapes
    NAME="$NAME" ITEM="$ITEM" awk -v f="$f" '
      function reason(s) { return s ~ /catch-all:[[:space:]]*[^[:space:]]/ }
      # the line above excuses a key only when it is a comment line carrying the reason
      function above(s) { return s ~ /^[[:space:]]*(#|\/\/)/ && reason(s) }
      function flag(n, s) { printf "%s:%d: %s\n", f, n, s }
      # the value without a trailing # or // comment, read outside quotes; an env file keeps
      # every character of the value, so it is not passed through this
      function uncomment(v,   i, c, q, out) {
        q = ""; out = ""
        for (i = 1; i <= length(v); i++) {
          c = substr(v, i, 1)
          # a backslash inside double quotes escapes the next character, so \" does not close them
          if (q == "\"" && c == "\\") { out = out c substr(v, i + 1, 1); i++; continue }
          if (q != "") { if (c == q) q = ""; out = out c; continue }
          if (c == "\"" || c == "\047") { q = c; out = out c; continue }
          # a comment starts after a space or a closing quote, so the // in a URL is not one
          if ((c == "#" || substr(v, i, 2) == "//") && (i == 1 || substr(v, i - 1, 1) ~ /[[:space:]"\047]/)) break
          out = out c
        }
        sub(/[[:space:]]+$/, "", out)
        return out
      }
      BEGIN { name = ENVIRON["NAME"]; item = ENVIRON["ITEM"]; prev = ""; block = 0; scalar = 0
              envfile = (f ~ /(\.env|env\.j2|\.env\.example)$/) }
      {
        line = $0
        if (line ~ /^[[:space:]]*(#|\/\/)/) { prev = line; next }
        match(line, /^[[:space:]]*/); indent = RLENGTH
        # the first line of a block scalar (key: >- / |) under a subscribe key is its value
        if (scalar) {
          if (line ~ /^[[:space:]]*$/) next
          scalar = 0
          if (indent > bindent) {
            v = line; sub(/^[[:space:]]*/, "", v)
            if (v ~ item && !bok && !above(prev)) flag(NR, line)
            prev = line; next
          }
        }
        # inside a YAML block list under a subscribe key: one item per "- " line
        if (block) {
          if (line ~ /^[[:space:]]*-[[:space:]]/ && indent >= bindent) {
            v = line; sub(/^[[:space:]]*-[[:space:]]*/, "", v)
            if (!envfile) v = uncomment(v)
            if (v ~ item && !bok && !reason(line) && !above(prev)) flag(NR, line)
            prev = line; next
          }
          if (line !~ /^[[:space:]]*$/) block = 0
        }
        s = line
        # a compose environment item in quotes ('KEY=...' or "KEY=..."): the quotes wrap the item
        wrap = ""
        if (match(s, /^[[:space:]]*-[[:space:]]+["\047][A-Za-z0-9_.-]+=/)) {
          sub(/^[[:space:]]*-[[:space:]]+/, "", s); wrap = substr(s, 1, 1); s = substr(s, 2)
        }
        sub(/^[[:space:]]*-[[:space:]]+/, "", s)        # compose environment list item
        sub(/^[[:space:]]*export[[:space:]]+/, "", s)   # export KEY=
        sub(/^[[:space:]]*/, "", s)
        if (match(s, /^["\047]?[A-Za-z0-9_.-]+["\047]?[[:space:]]*[:=]/) == 0) { prev = line; next }
        key = substr(s, 1, RLENGTH); v = substr(s, RLENGTH + 1)
        gsub(/["\047]|[[:space:]]*[:=]$/, "", key)
        if (tolower(key) !~ name) { prev = line; next }
        sub(/^[[:space:]]*/, "", v)
        if (wrap != "") { i = index(v, wrap); if (i) v = substr(v, 1, i - 1) }   # the item ends at its closing quote
        else if (!envfile) v = uncomment(v)
        if (v == "" || v ~ /^[|>]/) {                    # a block list, or a block scalar, follows
          if (v == "") block = 1; else scalar = 1
          bindent = indent; bok = reason(line) || above(prev)
          prev = line; next
        }
        if (v ~ item && !reason(line) && !above(prev)) flag(NR, line)
        prev = line
      }' "$f"
  done
}

targets() {
  git ls-files -- \
    'ops/ansible/roles/*/defaults/*' 'ops/ansible/roles/*/vars/*' 'ops/ansible/roles/*/templates/*' \
    'ops/ansible/group_vars/*' '*.env' '*env.j2' '*.env.example' \
    'ops/*.json5' 'ops/*.toml' 'ops/compose/*.yml' \
  | grep -v -E '(^|/)(tests?|molecule)/' || true
}

self_test() {
  local d rc=0 out
  d="$(mktemp -d)"; trap 'rm -rf "$d"' RETURN
  cat >"$d/bad.yml" <<'EOF'
audit_subscriber_subscribe_key: "**"
presence_health_watch_key: "**/presence/**"
bench_sub_keys: ["vendor-a/**", "*/sensors/**"]
x_subscribe_keys:
  - "acme/**"
  - "**"
folded_subscribe_key: >-
  **
later_sub_keys: ["zagros/**", "*/sensors/**"]
services:
  a:
    environment:
      - ZENOH_SUBSCRIBE_KEY=**
      ZENOH_WATCH_KEY: "${zenoh_watch_key:-**}"
EOF
  cat >"$d/bad.env" <<'EOF'
ZENOH_SUBSCRIBE_KEY=**
export ZENOH_SUB_KEY="**"
ZENOH_LISTEN_KEY={{ x_listen_key | default('**') }}
ZENOH_SUBSCRIBER_KEYS=acme/**,**
EOF
  cat >"$d/good.yml" <<'EOF'
# audit_subscriber_subscribe_key: "**"   a comment is not read
audit_subscriber_subscribe_key: "**"  # catch-all: records what its own site carries
# catch-all: the reason on the line above
other_subscribe_key: "**"
presence_health_watch_key: "acme/presence/**"
goat_zenoh_router_peer_read_key_exprs: ["**", "**/@adv/**"]
portal_carriage_read: "*/**"
subscriber_count: 3
# catch-all: the whole list is deliberate
y_subscribe_keys:
  - "**"
z_subscribe_keys:
  - "acme/**"
scoped_sub_keys: ["zagros/**"]
folded_watch_key: >-
  acme/**
not_a_key:
  - "**"
presence_health_watch_key: "zagros/presence/**" # scoped, "**" is not used
url_watch_key: "acme/**"  // a JSON5 comment, "**"
tight_watch_key: "zagros/**"// note, "**"
web_watch_key: http://example.test//a/**
environment:
  - 'ZENOH_WATCH_KEY=zagros/**' # scoped, "**" is not used
  - "ZENOH_WATCH_KEY=zagros/**" # scoped, "**" is not used
EOF
  cat >"$d/bad-next.yml" <<'EOF'
first_subscribe_key: "**"  # catch-all: a trailing reason excuses only its own line
second_subscribe_key: "**"
'quoted_subscribe_key': "**"
"dquoted_subscribe_key": "**"
escaped_subscribe_key: "zagros/\" # text, **"
environment:
  - 'ZENOH_SUBSCRIBE_KEY=**'
  - "ZENOH_SUBSCRIBE_KEY=**"
EOF
  cat >"$d/good.env" <<'EOF'
# catch-all: the reason above the line, which an env file keeps out of the value
ZENOH_SUBSCRIBE_KEY=**
ZENOH_SUBSCRIBE_KEY=acme/**,beta/**
ZENOH_WATCH_KEY={{ x_watch_key | default('acme/**') }}
EOF
  out="$(scan "$d/bad.yml" "$d/bad.env" "$d/bad-next.yml")"
  [ "$(grep -c . <<<"$out")" = 18 ] || { echo "self-test FAILED: wanted 18 violations in the bad fixtures, got:"; echo "$out"; rc=1; }
  out="$(scan "$d/good.yml" "$d/good.env")"
  [ -z "$out" ] || { echo "self-test FAILED: a good fixture was flagged:"; echo "$out"; rc=1; }
  printf 'watch_key: "**"  # catch-all:\n' >"$d/empty-reason.yml"
  out="$(scan "$d/empty-reason.yml")"
  [ -n "$out" ] || { echo "self-test FAILED: catch-all: with no reason was accepted"; rc=1; }
  [ $rc = 0 ] && echo "self-test ok"
  return $rc
}

case "${1:-}" in
  --self-test) self_test; exit $? ;;
  -h|--help) sed -n '3,29p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  -*) echo "check-no-catchall-subscription: unknown option $1" >&2; exit 2 ;;
esac

# a while-read loop, not mapfile: bats-bash32 runs this under bash 3.2
files=()
if [ $# -gt 0 ]; then
  # files named on the command line are read from the caller's directory, and each must exist
  for f in "$@"; do
    [ -f "$f" ] || { echo "check-no-catchall-subscription: no file $f" >&2; exit 2; }
    files+=("$f")
  done
else
  cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
  while IFS= read -r f; do files+=("$f"); done < <(targets)
fi
bad="$(scan "${files[@]}")"
if [ -n "$bad" ]; then
  echo "$bad"
  echo "check-no-catchall-subscription: $(grep -c . <<<"$bad") catch-all subscribe key(s) without a reason."
  echo "  Subscribe to the exact keys (goat topic ls, the portal catalogue), or put the reason on the"
  echo "  comment line directly above the key: '# catch-all: <why>' ('// catch-all: <why>' in JSON5)."
  echo "  A catch-all pulls every sample its router can be sent; today that includes other sites' data."
  exit 1
fi
echo "ok: no catch-all subscribe key without a reason (${#files[@]} files)"
