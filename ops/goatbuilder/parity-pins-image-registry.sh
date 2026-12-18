#!/usr/bin/env bash
# parity-pins-image-registry.sh — a goatnet's own image registry (ADR 1350,
# docs/design/goat-image-registry.md section 4) on both avenues.
# ops/pins/generate-pins.py and `goatbuilder pins` rewrite every image pin of a
# goatnet whose row names `image_registry:` the same way, and refuse the same
# tables in the same words.
#
# Cases: ops/goatbuilder/fixtures/pins-image-registry/*.yaml, each a whole pin
# table for the synthetic goatnet `zagros`, on a scratch copy of the tree
# (nothing committed moves). Each carries an `# expect: <exit> [needle]` line, an
# optional `# has: <text>` line (text zagros_a_hosts' pins.yml must hold),
# optional `# intent-has: <text>` and `# intent-lacks: <text>` lines, each
# repeatable (text each avenue's intent must hold, or must not), optional
# `# out-lacks: <text>` lines, repeatable (text neither avenue's output may
# hold), an
# optional `# trust: yes` line (every member's group_vars set the docker-engine
# client certificate settings) and optional `# ansible-file: <path> <text>` lines
# (each written to ops/ansible/<path>, a \n in the text a line break: a member
# file, an INI inventory, a host's vars). Both avenues exit as expected, print the needle,
# and on exit 0 write the same pins.yml for every member and the same intent
# components and capabilities.
#
# usage: parity-pins-image-registry.sh <goatbuilder binary>
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
BIN="${1:?usage: parity-pins-image-registry.sh <goatbuilder binary>}"
CASES="$REPO/ops/goatbuilder/fixtures/pins-image-registry"
SCRATCH="$(mktemp -d)"; trap 'rm -rf "$SCRATCH"' EXIT
MEMBERS="zagros_a_hosts zagros_b_hosts"

tree() { # $1 destination, $2 table, $3 trust (yes or empty), $4 ansible-file lines
  mkdir -p "$1"
  ( cd "$REPO" && for d in ops/pins ops/ansible/group_vars ops/ansible/roles ops/consistency ops/enrollment/public-keys ops/release; do [ -e "$d" ] && printf "%s\n" "$d"; done | tar cf - -T - ) | ( cd "$1" && tar xf - )
  for m in $MEMBERS; do
    mkdir -p "$1/ops/ansible/group_vars/$m"
    if [ "$3" = yes ]; then
      printf 'docker_engine_image_registry_ca_src: files/%s/registry-ca.crt\ndocker_engine_image_registry_client_cert_src: files/%s/client.cert\ndocker_engine_image_registry_client_key_src: files/%s/client.key\n' "$m" "$m" "$m" \
        > "$1/ops/ansible/group_vars/$m/registry-trust.yml"
    fi
  done
  while read -r path text; do
    [ -n "$path" ] || continue
    mkdir -p "$(dirname "$1/ops/ansible/$path")"
    printf '%b\n' "$text" > "$1/ops/ansible/$path"
  done <<< "${4:-}"
  cp "$2" "$1/ops/pins/fleet-pins.yaml"
}
resolved() { # $1 tree
  for m in $MEMBERS; do echo "== $m"; cat "$1/ops/ansible/group_vars/$m/pins.yml" 2>/dev/null || echo "(none)"; done
  echo "== intent components and capabilities"
  python3 - "$1/ops/consistency/intent/zagros/intent.json" <<'PY'
import json, sys
try:
    intent = json.load(open(sys.argv[1]))
    print(json.dumps({k: intent.get(k) for k in ("components", "capabilities")}, sort_keys=True, indent=1))
except (OSError, ValueError, KeyError) as e:
    print("(no intent: %s)" % type(e).__name__)
PY
}
refusal() { sed -E 's/^(ok    pins|FAIL  pins)  //; s/^(ERROR: |goatbuilder: |Error: )//' | grep -E 'image_registry|_image_registry|client certificate' | head -1 || true; }
run() { # $1 tree, $2 py|rs
  if [ "$2" = py ]; then ( cd "$1" && python3 ops/pins/generate-pins.py 2>&1 ); else "$BIN" -C "$1" pins --yes 2>&1; fi
}

fail=0; n=0
for case in "$CASES"/*.yaml; do
  name="$(basename "$case" .yaml)"; n=$((n + 1))
  read -r want needle < <(sed -n 's/^# expect: //p' "$case")
  has="$(sed -n 's/^# has: //p' "$case")"
  intent_has="$(sed -n 's/^# intent-has: //p' "$case")"
  intent_lacks="$(sed -n 's/^# intent-lacks: //p' "$case")"
  out_lacks="$(sed -n 's/^# out-lacks: //p' "$case")"
  trust="$(sed -n 's/^# trust: //p' "$case")"
  extra="$(sed -n 's/^# ansible-file: //p' "$case")"
  bad=""
  for av in py rs; do
    tree "$SCRATCH/$name/$av" "$case" "$trust" "$extra"
    set +e; out="$(run "$SCRATCH/$name/$av" "$av")"; rc=$?; set -e
    printf '%s\n' "$out" > "$SCRATCH/$name/$av.out"
    [ "$rc" = "$want" ] || bad="$bad $av exit $rc (want $want);"
    if [ -n "${needle:-}" ]; then
      grep -q -- "$needle" "$SCRATCH/$name/$av.out" || bad="$bad $av says no '$needle';"
    fi
    while IFS= read -r t; do
      [ -z "$t" ] || ! grep -qF -- "$t" "$SCRATCH/$name/$av.out" || bad="$bad $av says '$t';"
    done <<< "$out_lacks"
  done
  [ "$(refusal < "$SCRATCH/$name/py.out")" = "$(refusal < "$SCRATCH/$name/rs.out")" ] || bad="$bad the two avenues refuse in different words;"
  if [ "$want" = 0 ]; then
    [ "$(resolved "$SCRATCH/$name/py")" = "$(resolved "$SCRATCH/$name/rs")" ] || bad="$bad the two avenues resolve differently;"
    if [ -n "$has" ]; then
      grep -qF -- "$has" "$SCRATCH/$name/py/ops/ansible/group_vars/zagros_a_hosts/pins.yml" || bad="$bad zagros_a_hosts/pins.yml holds no '$has';"
    fi
    for av in py rs; do
      intent="$SCRATCH/$name/$av/ops/consistency/intent/zagros/intent.json"
      while IFS= read -r t; do
        [ -z "$t" ] || grep -qF -- "$t" "$intent" || bad="$bad $av intent holds no '$t';"
      done <<< "$intent_has"
      while IFS= read -r t; do
        [ -z "$t" ] || ! grep -qF -- "$t" "$intent" || bad="$bad $av intent holds '$t';"
      done <<< "$intent_lacks"
    done
  fi
  if [ -n "$bad" ]; then
    fail=1; echo "FAIL $name:$bad"
    printf '  py: %s\n' "$(refusal < "$SCRATCH/$name/py.out")"
    printf '  rs: %s\n' "$(refusal < "$SCRATCH/$name/rs.out")"
  else
    echo "ok   $name (exit $want${needle:+, $needle})"
  fi
done
[ "$n" -gt 0 ] || { echo "FAIL: no case under $CASES"; exit 1; }
if [ "$fail" != 0 ]; then echo "parity-pins-image-registry: FAILED"; exit 1; fi
echo "parity-pins-image-registry: $n cases, both avenues agree"
