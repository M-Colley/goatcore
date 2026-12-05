# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Inventory rows S1 and S2. Class 5: the id console's two onboarding backfill
# scripts write for the whole goatnet and run at the hub only, and each refuses
# at any other site (gate row I6). The hub is A, as goat_hub_site records it in
# each site's kratos database (../run.sh). While cut off, both scripts run on
# each site's mgmt host against that site's onboarding store file.
#
# Driven by: the real scripts, ops/scripts/backfill-invite-recipients.py and
# ops/goat-id-console/scripts/retro-backfill.py --fix-handles --apply, with
# ory_pg_path (../run.sh) sending the reader's postgres-a to that site. Each asks the site's
# own hub record through ory-site-is-hub.sh (ops/identity/ory_hub.py) before it
# opens the store.
#
# Pass beyond the common conditions: at B each script refuses with its catalog
# code (GB-566, GB-567) and B's store file is byte for byte as it was; at A the
# invite's address is filled and the retroactive row's handle repaired.

EXPECT=""

c5s_store() { # c5s_store <file>   an onboarding store as the SQLite console left it: one blank invite, one guessed handle
  python3 -I - "$1" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE onboard_invites (id TEXT PRIMARY KEY, status TEXT, candidate_email TEXT, "
            "created_at INTEGER, sent_at INTEGER, sent_via TEXT)")
con.execute("INSERT INTO onboard_invites VALUES ('inv-1', 'pending', '', 1, NULL, '')")
con.execute("CREATE TABLE onboard_proposals (id TEXT PRIMARY KEY, handle TEXT, email TEXT, status TEXT, retroactive INTEGER)")
con.execute("INSERT INTO onboard_proposals VALUES ('prop-retro-1', 'guessed', 'person@example.org', 'enrolled', 1)")
con.commit()
PY
}

seed() {
  local s
  mkdir -p "$SCRATCH/c5s"
  printf '%s\n' '{"ts": "2026-01-02T03:04:05.123456789Z", "action": "onboard_email_invite", "result": "ok", "target": {"invite_token_prefix": "inv-1"}, "after": {"to": "person@example.org"}}' \
    > "$SCRATCH/c5s/audit.jsonl"
  echo real-handle > "$SCRATCH/c5s/roster.txt"
  echo person@example.org,real-handle > "$SCRATCH/c5s/handle-map.txt"
  for s in a b; do c5s_store "$SCRATCH/c5s/onboard-$s.db"; done
}

c5s_run() { # c5s_run <site>   both scripts on that site's mgmt host; their stderr in $SCRATCH/<site>.invites and <site>.retro
  local s="$1"
  PATH="$(ory_pg_path "$s")" python3 "$REPO/ops/scripts/backfill-invite-recipients.py" \
    --db "$SCRATCH/c5s/onboard-$s.db" --audit "$SCRATCH/c5s/audit.jsonl" --apply > "$SCRATCH/$s.invites" 2>&1 || true
  PATH="$(ory_pg_path "$s")" python3 "$REPO/ops/goat-id-console/scripts/retro-backfill.py" \
    --db "$SCRATCH/c5s/onboard-$s.db" --roster "$SCRATCH/c5s/roster.txt" --handle-map "$SCRATCH/c5s/handle-map.txt" \
    --fix-handles --apply > "$SCRATCH/$s.retro" 2>&1 || true
}
c5s_sum() { python3 -I -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"; }
write_a() { c5s_run a; }
write_b() {
  c5s_sum "$SCRATCH/c5s/onboard-b.db" > "$SCRATCH/b.before"
  c5s_run b
  c5s_sum "$SCRATCH/c5s/onboard-b.db" > "$SCRATCH/b.after"
}

c5s_has() { # c5s_has <file> <text>  -> "yes" when the file holds the text, else what it holds
  if grep -qF "$2" "$1"; then echo yes; else cat "$1"; fi
}
c5s_q() { python3 -I -c 'import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute(sys.argv[2]).fetchone()[0])' "$@"; }
check() {
  expect_eq "b: backfill-invite-recipients refuses" \
    "$(c5s_has "$SCRATCH/b.invites" "backfill-invite-recipients refuses (GB-566)")" yes
  expect_eq "b: retro-backfill refuses" "$(c5s_has "$SCRATCH/b.retro" "retro-backfill refuses (GB-567)")" yes
  expect_eq "b: B's store unchanged by the refused scripts" "$(cat "$SCRATCH/b.after")" "$(cat "$SCRATCH/b.before")"
  expect_eq "a: the invite's address filled at the hub" \
    "$(c5s_q "$SCRATCH/c5s/onboard-a.db" "SELECT candidate_email FROM onboard_invites")" person@example.org
  expect_eq "a: the retroactive handle repaired at the hub" \
    "$(c5s_q "$SCRATCH/c5s/onboard-a.db" "SELECT handle FROM onboard_proposals")" real-handle
}
