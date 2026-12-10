#!/usr/bin/env bash
# parity-verify.sh — the parity gate for `goatbuilder verify` against
# `ops/scripts/deploy-component.sh --verify-only` (goatbuilder-conformance.md
# §The parity gate; ADR 1201: both avenues stay functional).
#
# Both are run in dry-run mode for every component the pins declare on each
# goatnet named, and the facts that decide what a verification reads are
# compared: the member groups and the transport, the play and its target flag
# (printed by both), the ledger component, and per group the digest the
# verification requires. Any difference fails. No host is touched.
#
#
# Off the mesh, run it as CI does: `GOAT_MESH_PROBE=0 parity-verify.sh …`. The
# script avenue probes each goatnet's mesh host on tcp/22 to decide the
# transport, and a laptop that is not on the mesh waits for that probe on every
# component rather than failing, so the gate looks hung.
#
# usage: parity-verify.sh <path-to-goatbuilder-binary> [goatnet ...]
#        (default goatnets: every live rung in ops/release/ladder.yaml)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
BIN="${1:?usage: parity-verify.sh <goatbuilder binary> [goatnet ...]}"; shift || true
GOATNETS=("$@")
if [ ${#GOATNETS[@]} -eq 0 ]; then
  while IFS= read -r g; do [ -n "$g" ] && GOATNETS+=("$g"); done < <(python3 - "$REPO/ops/release/ladder.yaml" <<'PY'
import sys, yaml
for r in (yaml.safe_load(open(sys.argv[1])) or {}).get("rungs") or []:
    if r.get("status") == "live": print(r["goatnet"])
PY
)
fi
COMPONENTS=()
while IFS= read -r c; do [ -n "$c" ] && COMPONENTS+=("$c"); done < <(python3 - "$REPO/ops/pins/fleet-pins.yaml" <<'PY'
import sys, yaml
print("\n".join(sorted((yaml.safe_load(open(sys.argv[1])) or {}).get("components") or {})))
PY
)

# The facts, in a form both sides can be reduced to.
script_facts() {   # <component> <goatnet>
  "$REPO/ops/scripts/deploy-component.sh" "$1" --goatnet "$2" --verify-only --dry-run 2>&1 | python3 -c '
import re, sys
for line in sys.stdin:
    line = line.strip()
    if line.startswith("deploy-component: "): print("refused", line[len("deploy-component: "):]); continue
    m = re.match(r"goatnet \S+ \(\S+\): groups \[(.*)\] via (\w+)", line)
    if m: print("groups", m.group(1)); print("transport", m.group(2)); continue
    m = re.match(r"playbook none: .*; ledger component (\S+)$", line)
    if m: print("play none"); print("ledger", m.group(1)); continue
    m = re.match(r"playbook (\S+) (.*?)<group>; ledger component (\S+)", line)
    if m: print("play", m.group(1)); print("flag", m.group(2).strip()); print("ledger", m.group(3)); continue
    m = re.match(r"(\S+): deploying (\S+)", line)
    if m: print("ref", m.group(1), m.group(2)); continue
    m = re.match(r"DRY: would read \S+ on (\S+) and require ref digest (\S+)", line)
    if m: print("digest", m.group(1), m.group(2))
    m2 = re.search(r"DRY: would read \S+ on (\S+) .* and served payloads (\{.*\})$", line)
    if m2: print("served", m2.group(1), m2.group(2))
    if m or m2: continue
    m = re.match(r"skipping \(absent: true, topology not skew\): (.*)", line)
    if m: print("skipped", " ".join(sorted(m.group(1).split()))); continue
    m = re.match(r"(\S+): no \S+ in \S+ — nothing declared, skipping", line)
    if m: print("undeclared", m.group(1)); continue
' | sort
}
binary_facts() {   # <component> <goatnet>
  "$BIN" -C "$REPO" -o json verify "$1" --env "$2" --dry-run 2>&1 | python3 -c '
import json, re, sys
raw = sys.stdin.read()
try: r = json.loads(raw)
except Exception:
    for line in raw.splitlines():
        if line.startswith("goatbuilder: "): print("refused", line[len("goatbuilder: "):])
    sys.exit()
for c in r["checks"]:
    n, d = c["name"], c["detail"]
    if n.endswith("/transport"):
        m = re.match(r"groups \[(.*)\] via (\w+)", d); print("groups", m.group(1)); print("transport", m.group(2))
    elif n.endswith("/playbook") and d.startswith("none: "):
        m = re.search(r"; ledger component (\S+)$", d); print("play none"); print("ledger", m.group(1))
    elif n.endswith("/playbook"):
        m = re.match(r"(\S+) (.*?)<group>; ledger component (\S+)", d); print("play", m.group(1)); print("flag", m.group(2).strip()); print("ledger", m.group(3))
    elif n.endswith("/deploy"):
        g = n.split("/")[1]; m = re.match(r"DRY: deploying (\S+):", d); print("ref", g, m.group(1))
    elif n.endswith("/verify"):
        g = n.split("/")[1]; m = re.search(r"require ref digest (\S+)", d); print("digest", g, m.group(1))
        m2 = re.search(r" and served payloads (\{.*\})$", d)
        if m2: print("served", g, m2.group(1))
    elif n.endswith("/skipped"):
        m = re.search(r"skew: (.*)", d); print("skipped", " ".join(sorted(m.group(1).split())))
    elif "nothing declared, skipping" in d:
        print("undeclared", n.split("/")[1])
' | sort
}

fail=0; n=0
for g in "${GOATNETS[@]}"; do
  for c in "${COMPONENTS[@]}"; do
    n=$((n+1))
    a="$(script_facts "$c" "$g" || true)"; b="$(binary_facts "$c" "$g" || true)"
    if [ "$a" != "$b" ]; then
      fail=$((fail+1)); echo "PARITY FAIL: $c on $g"
      { diff <(printf '%s\n' "$a") <(printf '%s\n' "$b") || true; } | sed 's/^/    /' | head -20
    fi
  done
done
[ "${n:-0}" -gt 0 ] || { echo "parity FAIL: nothing was compared (no inputs read — is PyYAML importable by python3?)"; exit 1; }
if [ "$fail" = 0 ]; then echo "parity ok: $n component/goatnet pairs verify identically (deploy-component.sh --verify-only vs goatbuilder verify, dry run)"; else echo "parity FAIL: $fail of $n pairs differ"; exit 1; fi
