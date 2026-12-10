#!/usr/bin/env bash
# Behavioural test for spire-trust-sync's agent rescue (arm 2). It renders the
# real template with the rescue on, runs the rendered script against a fake
# `docker`, and reads what it minted, wrote and recreated.
#
# The rescue mints a join token for a spire-agent that restarts with "join
# token does not exist". An agent the server has banned removes its own SVID
# and restarts with that same error, so the rescue must ask the server first:
#
#   1. this node's agent is banned   -> no token, .env.spire unchanged, the
#                                       agent not recreated, on every run.
#   2. this node's agent was evicted -> a token is minted, written to
#                                       .env.spire, and the agent recreated.
#   3. another node's agent banned   -> this node is still rescued.
#   4. the server's records cannot   -> no token: a ban the run cannot see
#      be read                          is not taken as no ban.
#
#   ops/ansible/roles/spire/tests/trust-sync-rescue-test.sh
#
# Exit 0 = pass, 1 = fail, 2 = a prerequisite (python3+jinja2, openssl) missing.
set -uo pipefail

command -v openssl >/dev/null 2>&1 || { echo "ERROR: openssl required" >&2; exit 2; }
python3 -c 'import jinja2' 2>/dev/null || { echo "ERROR: jinja2 required (pip install jinja2)" >&2; exit 2; }

HERE="$(cd "$(dirname "$0")" && pwd)"
TPL_DIR="$HERE/../templates"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fails=0
check() { if [ "$1" = 0 ]; then printf '  PASS: %s\n' "$2"; else printf '  FAIL: %s\n' "$2"; fails=$((fails + 1)); fi; }
is() { if [ "$1" = "$2" ]; then check 0 "$3"; else check 1 "$3 (got '$1', want '$2')"; fi; }

mkdir -p "$WORK/bin" "$WORK/compose" "$WORK/server"
openssl req -x509 -newkey rsa:2048 -nodes -keyout /dev/null -out "$WORK/own.pem" -days 2 \
  -subj "/CN=own-ca" >/dev/null 2>&1
: > "$WORK/router-trust.pem"

TD="zagros.goat.example"
NODE="agent/thor"
# The node's agents: each join token was minted for spiffe://<td>/<node>, so
# each agent attested with one is the parent of an entry for that ID.
entries() {  # $@ = agent ids (paths) that parent an entry for the node
  local out="" p
  for p in "$@"; do
    out="$out${out:+,}{\"parent_id\":{\"path\":\"$p\",\"trust_domain\":\"$TD\"},\"spiffe_id\":{\"path\":\"/$NODE\",\"trust_domain\":\"$TD\"}}"
  done
  printf '{"entries":[%s],"next_page_token":""}\n' "$out"
}
agents() {  # $@ = "path:banned" pairs
  local out="" a
  for a in "$@"; do
    out="$out${out:+,}{\"attestation_type\":\"join_token\",\"banned\":${a##*:},\"id\":{\"path\":\"${a%%:*}\",\"trust_domain\":\"$TD\"}}"
  done
  printf '{"agents":[%s],"next_page_token":""}\n' "$out"
}

# A fake `docker`: the server answers from $FAKE/entries.json and
# $FAKE/agents.json (a missing file is a failed call); every token generate
# appends to $FAKE/mints; compose records the recreate.
cat > "$WORK/bin/docker" <<'SHIM'
#!/usr/bin/env bash
case "$1" in
  exec)
    shift; [ "$1" = "-i" ] && shift; shift 2
    case "$1 $2" in
      "healthcheck "*) exit 0 ;;
      "bundle show") cat "$FAKE/own.pem"; exit 0 ;;
      "entry show") [ -f "$FAKE/entries.json" ] || { echo "Error: rpc error: code = Unavailable" >&2; exit 1; }; cat "$FAKE/entries.json"; exit 0 ;;
      "agent list") [ -f "$FAKE/agents.json" ] || { echo "Error: rpc error: code = Unavailable" >&2; exit 1; }; cat "$FAKE/agents.json"; exit 0 ;;
      "token generate") n=$(( $(wc -l < "$FAKE/mints") + 1 )); echo "token-$n" >> "$FAKE/mints"; echo "Token: token-$n"; exit 0 ;;
    esac
    exit 1 ;;
  ps) printf 'spire-server\tUp 2 hours\nspire-agent\tRestarting (1) 3 seconds ago\n'; exit 0 ;;
  logs) echo 'level=error msg="Agent crashed" error="failed to attest: join token does not exist or has already been used"'; exit 0 ;;
  compose) echo "recreate" >> "$FAKE/recreates"; exit 0 ;;
  restart) exit 0 ;;
esac
exit 1
SHIM
chmod +x "$WORK/bin/docker"
export FAKE="$WORK"

TPL_DIR="$TPL_DIR" DATA_DIR="$WORK" python3 - > "$WORK/spire-trust-sync.sh" <<'PY'
import os
from jinja2 import Environment, FileSystemLoader
env = Environment(loader=FileSystemLoader(os.environ["TPL_DIR"]), trim_blocks=True)
env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("y", "yes", "on", "1", "true", "t", "1.0")
print(env.get_template("spire-trust-sync.sh.j2").render(
    ansible_managed="TEST RENDER",
    spire_data_dir=os.environ["DATA_DIR"],
    spire_compose_dir=os.environ["DATA_DIR"] + "/compose",
    spire_bin_dir="/opt/spire/bin",
    spire_trust_domain="zagros.goat.example",
    spire_agent_node_path="agent/thor",
    spire_agent_rescue_enabled=True,
    spire_trust_sync_interval="15min",
    spire_trust_sync_router_trust_file=os.environ["DATA_DIR"] + "/router-trust.pem",
    spire_trust_sync_restart_containers=["edge-router"],
    spire_federation_enabled=False,
))
PY
chmod +x "$WORK/spire-trust-sync.sh"

reset() { : > "$WORK/mints"; : > "$WORK/recreates"; printf 'SPIRE_JOIN_TOKEN=used-token\n' > "$WORK/compose/.env.spire"; rm -f "$WORK/entries.json" "$WORK/agents.json"; }
run() { PATH="$WORK/bin:$PATH" "$WORK/spire-trust-sync.sh" > "$WORK/out.log" 2>&1; }
minted() { wc -l < "$WORK/mints" | tr -d ' '; }
recreated() { wc -l < "$WORK/recreates" | tr -d ' '; }
env_token() { sed -n 's/^SPIRE_JOIN_TOKEN=//p' "$WORK/compose/.env.spire"; }

echo "1. this node's agent is banned"
reset
entries /spire/agent/join_token/old > "$WORK/entries.json"
agents /spire/agent/join_token/old:true > "$WORK/agents.json"
run; run
is "$(minted)" 0 "no join token is minted, over two runs"
is "$(env_token)" used-token ".env.spire keeps the used token"
is "$(recreated)" 0 "the agent is not recreated"
if grep -q "banned" "$WORK/out.log"; then check 0 "the run says the agent is banned"; else check 1 "the run says the agent is banned"; fi

echo "2. this node's agent was evicted"
reset
entries /spire/agent/join_token/old > "$WORK/entries.json"
agents > "$WORK/agents.json"
run
is "$(minted)" 1 "one join token is minted"
is "$(env_token)" token-1 ".env.spire carries the new token"
is "$(recreated)" 1 "the agent is recreated"

echo "3. another node's agent is banned"
reset
entries /spire/agent/join_token/old > "$WORK/entries.json"
agents /spire/agent/join_token/other:true /spire/agent/join_token/old:false > "$WORK/agents.json"
run
is "$(minted)" 1 "this node is rescued"
is "$(recreated)" 1 "the agent is recreated"

echo "4. the server's records cannot be read"
reset
entries /spire/agent/join_token/old > "$WORK/entries.json"
run
is "$(minted)" 0 "no join token is minted"
is "$(env_token)" used-token ".env.spire keeps the used token"

if [ "$fails" -eq 0 ]; then echo "PASS: trust-sync rescue"; exit 0; fi
echo "FAIL: $fails check(s)"; exit 1
