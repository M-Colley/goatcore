#!/usr/bin/env bash
# F-312 — an explicit `-f` set silently drops the ACME overlay, and traefik
# comes back without its certificate resolver.
#
# THE TRAP, in the words of the fix that half-closed it. traefik-acme.yml
# pins COMPOSE_FILE in /opt/mgmt-host/.env so a BARE `docker compose` keeps the
# overlay, and its own comment says:
#
#     "Explicit -f flags still override it, so every scoped call in the roles
#      (`-f docker-compose.yml -f <overlay> up -d <service>`) behaves exactly
#      as before."
#
# That rests on an assumption nothing else enforces: that a scoped call names
# its service. A call that passes an explicit -f set — which overrides the pin —
# and then runs a BARE `up -d` rebuilds the whole stack including traefik,
# without the resolver.
#
# So the pin is not a general safety net: it protects the bare command and is
# defeated by the very calls the comment assumed were safe.
#
# THE PRECISE RULE. A compose call is dangerous only if it can RECREATE TRAEFIK:
#
#   it is an `up`, AND it passes an explicit -f set including docker-compose.yml
#   (which overrides the pin), AND it either names no service at all or names
#   traefik itself.
#
# A call that names its own services — `up -d spire-server` — cannot touch
# traefik and needs no overlay. A `pull` recreates nothing. Neither is flagged:
# a check that fires on things that are not bugs trains people to skim it, and
# then the real one goes past unread.
#
# THE SAME TRAP, LAN SIDE. On a LAN site lan-traefik-routes.yml renders
# docker-compose.lan-tls.yml: traefik mounts the internal-CA certificate tree,
# and management-a takes SSL_CERT_FILE, the bundle holding the goatnet's root,
# so its JWKS fetch from the public issuer URL (through traefik) trusts the
# goatnet's own certificate. A call that recreates traefik or management-a with
# an explicit -f set and no lan-tls overlay drops both: every dashboard call then
# answers 401 "Token invalid". So a call that can recreate traefik or
# management-a names docker-compose.lan-tls.yml too, guarded by its stat, as it
# names the ACME overlay. One-line `cmd:` entries and absolute -f paths count.
#
# Usage:  ops/ci/check-compose-overlay-safety.sh [repo-root]
# Rollback: rm this file + its workflow step.
set -euo pipefail

ROOT="${1:-$(cd "$(dirname "$0")/../.." && pwd)}"

python3 - "$ROOT" <<'PY'
import re, sys, pathlib

root = pathlib.Path(sys.argv[1])
ans = root / "ops" / "ansible"
if not ans.is_dir():
    print(f"FAIL: {ans} not found", file=sys.stderr)
    sys.exit(2)

# Calls that legitimately manage the overlay itself, or that run somewhere other
# than the mgmt-host compose dir. Each needs a reason, not just a path.
ALLOW = {
    # renders and applies the overlay; naming it is the whole point
    "ops/ansible/traefik-acme.yml": "owns the ACME overlay",
    # LAN-only TLS path with its own overlay, documented in-file
    "ops/ansible/lan-traefik-routes.yml": "lan-tls overlay, LAN-only vhosts",
}

CMD = re.compile(
    r"cmd:\s*>-?\s*\n((?:[ \t]+\S.*\n|[ \t]*\n)+?)(?=[ \t]*(?:chdir|register|changed_when|when|args|environment|creates|removes)\s*:|[ \t]*-\s|\Z)"
)
ONE_LINE = re.compile(r"cmd:[ \t]*(docker compose[^\n]*)")
BASE = re.compile(r"-f\s+\S*docker-compose\.yml(?=\s|$)")

problems = []
for p in sorted(ans.rglob("*.yml")):
    rel = str(p.relative_to(root))
    if rel in ALLOW:
        continue
    try:
        text = p.read_text()
    except Exception:
        continue
    calls = [(m.start(), m.group(1)) for m in CMD.finditer(text)]
    calls += [(m.start(), m.group(1)) for m in ONE_LINE.finditer(text)]
    for start, block in calls:
        if "docker compose" not in block:
            continue
        flat = " ".join(x.strip() for x in block.splitlines() if x.strip())
        if not BASE.search(flat):
            continue  # bare call — the COMPOSE_FILE pin protects it
        up = re.search(r"\b(?:up|create)\b((?:\s+-{1,2}[\w-]+)*)(.*)$", flat)
        if not up:
            continue  # pull / config / logs — recreates nothing
        named = [w for w in up.group(2).split() if w and not w.startswith("-")
                 and not w.startswith("{%") and not w.startswith("{{")]
        touches_traefik = (not named) or ("traefik" in named)
        touches_mgmt = (not named) or ("management-a" in named)
        line = text[:start].count("\n") + 1
        if touches_traefik and "docker-compose.acme.yml" not in flat:
            why = ("`up -d` names no service, so it rebuilds traefik too, and the -f set "
                   "drops the ACME overlay") if not named else \
                  "recreates traefik with an -f set that drops the ACME overlay"
            problems.append((rel, line, why, flat))
        if (touches_traefik or touches_mgmt) and "docker-compose.lan-tls.yml" not in flat:
            what = " and ".join(s for s, t in (("traefik", touches_traefik), ("management-a", touches_mgmt)) if t)
            problems.append((rel, line, f"recreates {what} with an -f set that drops the lan-tls overlay", flat))

if problems:
    print("compose overlay safety: FAIL\n", file=sys.stderr)
    for rel, line, why, flat in problems:
        print(f"  {rel}:{line}", file=sys.stderr)
        print(f"      {why}", file=sys.stderr)
        print(f"      {flat[:150]}", file=sys.stderr)
        print(file=sys.stderr)
    print(
        "  An explicit -f set OVERRIDES the COMPOSE_FILE pin in .env. If the call does not\n"
        "  name docker-compose.acme.yml, traefik is recreated WITHOUT its certificate\n"
        "  resolver and every vhost falls to TRAEFIK DEFAULT CERT — which takes the goatnet\n"
        "  off management, including the mgmt hosts themselves.\n\n"
        "  On a LAN site the same holds for docker-compose.lan-tls.yml: without it traefik\n"
        "  loses the internal-CA certificate tree and management-a its trust in the goatnet's\n"
        "  root, and every dashboard call answers 401 Token invalid.\n\n"
        "  Fix: stat each overlay and add `{% if <var>.stat.exists %}-f docker-compose.acme.yml{% endif %}`\n"
        "  (and the same for docker-compose.lan-tls.yml),\n"
        "  and name the services the role owns instead of a bare `up -d`.\n"
        "  See docs/findings/F-312-bare-docker-compose-drops-the-acme-overlay.md.",
        file=sys.stderr,
    )
    sys.exit(1)

print("compose overlay safety: PASS — every explicit -f set carries the ACME and lan-tls overlays")
print("  and names its services.")
PY
