#!/usr/bin/env bash
# shellcheck disable=SC2034  # RUN, SCRATCH, LOGDUMP and the helpers are read by the sourced scenarios
# Island-mode partition harness (ADR 1165 D5; design island-mode-multi-writer.md §6;
# scenarios: island-mode-write-inventory.md §10).
#
# Grown from ../partition-revoke/run.sh and sharing its two-site library
# (../lib/two-site.sh). Two postgres-spock sites carry the real NetBird
# management, Kratos and Hydra schemas at the fleet's pinned versions, joined
# by Spock subscriptions both ways over the repsets the roles declare
# (spock-mesh-peering: netbird_mgmt; ory-narrow-repset: ory_narrow), with the
# ADR 1193 revocation guard installed as those roles install it. The admin
# stores ride along (admin-stores.sh): the portal registry at the portal's
# schema, and the id console with an onboard-runner at each site, their
# databases replicated over repsets no role declares yet.
#
# Each scenario in scenarios/<name>.sh (named exactly as inventory §10):
#   seed        optional, at A before the cut, replicated to B
#   write_a     at A while cut off
#   write_b     at B while cut off
#   after_kill  optional, with HARNESS_FAULT=kill: after the killed site's
#               database is started again, before the heal; given the site.
#               The kill ends every process the scenario ran in that container
#               (docker exec sessions, so a LISTEN) and every database session
#               with its session state (temporary tables, session settings,
#               advisory locks); committed rows stay. A scenario that holds any
#               of these into the killed site opens them again here. Called
#               only when the scenario defines it
#   after_heal  optional, the hub (A) after heal
#               then one run of spock-hub-directives.sh at each site, as its
#               timer does, with the owner's re-assert on
#   check       the scenario's own pass condition
#   EXPECT      every spock.exception_log / spock.resolutions row the
#               scenario accounts for: "<site> <db> <exception|resolution> <table> <type> <count>"
# Partition = both subscriptions disabled; heal = both enabled; then wait
# until each site's slots have confirmed the other's WAL.
#
# Common pass conditions (design §6), checked after every scenario:
#   1. drift-watch (ops/ansible/roles/spock-drift-watch) reports every
#      replicated table equal;
#   2. every exception_log / resolutions row is in the scenario's EXPECT set;
#   3. no setup key, token, peer key or login identifier is issued to two
#      subjects, and an identifier resolves to the same identity at both sites.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:smoke ./run.sh [scenario ...]
#   Needs a psql client on the host PATH: drift-watch runs it for the baseline and
#   every scenario's check (CI's runner has one; a run without it stops at the baseline).
#   KEEP=1 leaves the containers up.
#   HARNESS_MODE=delay (gate row I6) runs each scenario inside a replication
#   delay instead of across a cut: both subscriptions stay on, each site's
#   changes reach the other HARNESS_DELAY_SECONDS (default 15) late
#   (../lib/replication-delay.sh), write_a and write_b run inside that window,
#   then the delay is cleared and replication catches up. A scenario whose
#   writes take longer than the delay fails: they were not inside it. A
#   scenario that declares CUT_ONLY='<why>' holds only across a cut; a delay
#   run reports it not run, with the reason (HARNESS_CUT_ONLY=1 lists them).
#   The default, HARNESS_MODE=cut, is the cut above.
#   Two runs on one machine need their own names and ports (a run removes only
#   containers under its own prefix): HARNESS_PFX (default ph), HARNESS_NET
#   (partition-harness-net), and the host ports HARNESS_PORT_PG_A (25432),
#   HARNESS_PORT_PG_B (25433), HARNESS_PORT_KRATOS_A (24434),
#   HARNESS_PORT_KRATOS_B (24534), HARNESS_PORT_HYDRA (24445),
#   HARNESS_PORT_CONSOLE_A (28080), HARNESS_PORT_CONSOLE_B (28081),
#   HARNESS_PORT_NBM_A (28090), HARNESS_PORT_NBM_B (28091): a site's NetBird
#   management API, for the hub directives applier (netbird-client.sh).
#   HARNESS_PORT_NBAPI_A (28092), HARNESS_PORT_NBAPI_B (28093): a site's
#   NetBird API stand-in that records writes, for the NetBird tools' refusals
#   off the hub (scenarios/netbird-c5-tools-off-hub-refused.sh).
#   A scenario argument with a slash is a file run as a scenario but outside
#   inventory §10's coverage: the harness's own self-tests, selftest/*.sh.
#   HARNESS_FAULT (ADR 1322; ../lib/faults.sh; the nightly chaos run,
#   .github/workflows/chaos-nightly.yml) injects one fault class into every
#   scenario, in cut mode only: none (the default); loss (the link between
#   the two databases drops and delays packets for the whole scenario);
#   skew (site B's database clock runs FAULT_SKEW_SECONDS, default -120, off
#   the host's: the image is IMAGE with libfaketime added); kill (site B's
#   database container, or HARNESS_FAULT_SITE's, is killed with SIGKILL and
#   started again after both sides' island writes, before the heal); oneway
#   (in place of the subscription cut, site A's connections to site B's
#   database are dropped, so A's writes keep reaching B while B's do not
#   reach A, until the heal removes the drop). Under any fault the wait after
#   the heal keeps trying up to HARNESS_FAULT_HEAL_CEILING seconds (default
#   600), so a slow heal is measured as a convergence time and the run goes on.
#   HARNESS_PLANT (ADR 1322 decision 5, step 3) plants a known defect, so the
#   nightly run shows it catches one: none (the default); skip-hub-check
#   (after the hub is named, goat_is_hub_node at both sites says every node is
#   the hub, so a site that is not the hub can grant PLATFORM-ADMIN and the
#   hub applies it: scenarios/kratos-c2-platform-admin-grant-hub-only.sh must
#   then fail). Never set outside that check.
#   Every scenario records its convergence time, heal to both sites' slots
#   confirmed, in HARNESS_CONVERGE (default a file in the run's work
#   directory: scenario, seconds); with HARNESS_CONVERGE_BOUND=<seconds> set,
#   a scenario that took longer fails. HARNESS_FAILS, when set, names a file
#   that gets every failure of every scenario, one per line: scenario, failure
#   (RESULTS keeps only the first).
#   HARNESS_SHARD=i/n, with no scenario named, runs every n-th scenario file
#   starting at the i-th (0-based, in sorted order), so n runs with i = 0..n-1
#   run each scenario exactly once between them. HARNESS_LIST=1 prints the
#   scenarios this run would take, one per line, and exits before any container.
#   NetBird clients (netbird-client.sh, opt-in per scenario): nbc_up,
#   nbc_key, nbc_enrol <site> <name> <key>, then nbc_serial / nbc_peers /
#   nbc_received / nbc_ignored <name> and nbc_wait_serial <name> <min>: the
#   network map serial and remote peer count a NetBird peer enrolled at a
#   site's own management last accepted. Built and started only for a
#   scenario that calls them; containers $PFX-nbm-<site> and $PFX-nbc-<name>,
#   on HARNESS_NET; management's HTTP API on 127.0.0.1:HARNESS_PORT_NBM_<site>.
#   A host port held by a client connection (open, or in TIME-WAIT) is waited
#   for, up to TS_PORT_WAIT seconds (default 120); see ts_run_published in
#   ../lib/two-site.sh.

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
cd "$HERE"

# The scenario files this run takes: the named ones, or all of them, or this
# run's share of all of them (HARNESS_SHARD).
select_scenarios() {
  local all=(scenarios/*.sh) i n k
  if [[ $# -gt 0 ]]; then
    for k in "$@"; do
      # A name with a slash is a file (a harness self-test, selftest/*.sh), not an inventory scenario.
      if [[ "$k" == */* ]]; then echo "$k"; else echo "scenarios/$k.sh"; fi
    done
    return
  fi
  if [[ -z "${HARNESS_SHARD:-}" ]]; then printf '%s\n' "${all[@]}"; return; fi
  [[ "$HARNESS_SHARD" =~ ^([0-9]+)/([1-9][0-9]*)$ ]] || { echo "HARNESS_SHARD is i/n with 0 <= i < n, not '$HARNESS_SHARD'" >&2; return 2; }
  i="${BASH_REMATCH[1]}"; n="${BASH_REMATCH[2]}"
  (( i < n )) || { echo "HARNESS_SHARD is i/n with 0 <= i < n, not '$HARNESS_SHARD'" >&2; return 2; }
  for k in "${!all[@]}"; do (( k % n == i )) && echo "${all[$k]}"; done
  return 0
}
# cut_only_reason <file>: a scenario that holds only across a cut declares
# CUT_ONLY='<why>' on a line of its own (its subject outlasts any replication
# delay, or needs the sites unable to replicate); prints the reason, or nothing.
cut_only_reason() { sed -n "s/^CUT_ONLY='\(.*\)'\$/\1/p" "$1"; }
if [[ "${HARNESS_LIST:-}" == 1 ]]; then select_scenarios "$@"; exit; fi
if [[ "${HARNESS_CUT_ONLY:-}" == 1 ]]; then
  while IFS= read -r f; do
    why="$(cut_only_reason "$f")"
    [[ -z "$why" ]] || printf '%s\t%s\n' "$(basename "$f" .sh)" "$why"
  done < <(select_scenarios "$@")
  exit
fi

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
PFX="${HARNESS_PFX:-ph}"
NET="${HARNESS_NET:-partition-harness-net}"
# Kratos on the FIPS image runs fips140=only: Go refuses an HMAC key under 112 bits, and the
# Postgres SCRAM login uses this password as one, so it must be at least 14 bytes.
PW="partition-harness-not-secret"
TS_PORT_a="${HARNESS_PORT_PG_A:-25432}"
TS_PORT_b="${HARNESS_PORT_PG_B:-25433}"
# shellcheck source=../lib/two-site.sh
source ../lib/two-site.sh
# shellcheck source=../lib/replication-delay.sh
source ../lib/replication-delay.sh
# shellcheck source=../lib/faults.sh
source ../lib/faults.sh
MODE="${HARNESS_MODE:-cut}"
DELAY="${HARNESS_DELAY_SECONDS:-15}"
case "$MODE" in
  cut) ;;
  delay)
    case "$DELAY" in ''|*[!0-9]*|0) echo "HARNESS_DELAY_SECONDS='$DELAY' is not a whole number of seconds above 0" >&2; exit 2 ;; esac ;;
  *) echo "HARNESS_MODE='$MODE' is not cut or delay" >&2; exit 2 ;;
esac
echo "  mode: $MODE$([[ "$MODE" == delay ]] && echo " (${DELAY}s)")"
FAULT="${HARNESS_FAULT:-none}"
FAULT_SITE="${HARNESS_FAULT_SITE:-b}"
fault_valid "$FAULT" || exit 2
case "$FAULT_SITE" in a|b) ;; *) echo "HARNESS_FAULT_SITE='$FAULT_SITE' is not a or b" >&2; exit 2 ;; esac
if [[ "$FAULT" != none && "$MODE" != cut ]]; then
  echo "HARNESS_FAULT=$FAULT runs in cut mode only, not HARNESS_MODE=$MODE" >&2; exit 2
fi
CONVERGE_BOUND="${HARNESS_CONVERGE_BOUND:-}"
[[ -z "$CONVERGE_BOUND" || "$CONVERGE_BOUND" =~ ^[1-9][0-9]*$ ]] || { echo "HARNESS_CONVERGE_BOUND='$CONVERGE_BOUND' is not a whole number of seconds above 0" >&2; exit 2; }
echo "  fault: $FAULT$([[ "$FAULT" == kill ]] && echo " (site $FAULT_SITE)")"
PLANT="${HARNESS_PLANT:-none}"
case "$PLANT" in none|skip-hub-check) ;; *) echo "HARNESS_PLANT='$PLANT' is not none or skip-hub-check" >&2; exit 2 ;; esac
[[ "$PLANT" == none ]] || echo "  planted defect: $PLANT"

PY=(python3 "$HERE/harness.py")
DBS=(netbird kratos hydra)
ACCT="harnessacct000000000"
RUN="$(date +%s)"
WORK="$(mktemp -d)"
RESULTS="${RESULTS:-$WORK/results.tsv}"
: > "$RESULTS"
CONVERGE="${HARNESS_CONVERGE:-$WORK/converge.tsv}"
: > "$CONVERGE"
FAILS="${HARNESS_FAILS:-}"
[[ -z "$FAILS" ]] || : > "$FAILS"
KRATOS_ADMIN_a="${HARNESS_PORT_KRATOS_A:-24434}"; KRATOS_ADMIN_b="${HARNESS_PORT_KRATOS_B:-24534}"
HYDRA_ADMIN="${HARNESS_PORT_HYDRA:-24445}"
SHARED_NID="$(python3 -c 'import yaml,sys; print(yaml.safe_load(open(sys.argv[1]))["ory_shared_nid"])' "$REPO/ops/ansible/roles/ory/defaults/main.yml")"
PRESEED_TS="$(python3 -c 'import yaml,sys; print(yaml.safe_load(open(sys.argv[1]))["ory_shared_preseed_ts"])' "$REPO/ops/ansible/roles/ory/defaults/main.yml")"

EXTRA=("$PFX-nb-a" "$PFX-nb-b" "$PFX-kratos-a" "$PFX-kratos-b" "$PFX-hydra-a")
# shellcheck source=admin-stores.sh
source "$HERE/admin-stores.sh"
# shellcheck source=netbird-client.sh
source "$HERE/netbird-client.sh"
files=()
while IFS= read -r f; do files+=("$f"); done < <(select_scenarios "$@")
[[ ${#files[@]} -gt 0 ]] || { echo "no scenario selected" >&2; exit 2; }
cleanup() {
  [[ "${KEEP:-0}" == 1 ]] && { echo "KEEP=1, leaving containers up"; return; }
  nbc_down
  ts_down "${EXTRA[@]}"
  rm -rf "$WORK"
}
trap cleanup EXIT
nbc_down
ts_down "${EXTRA[@]}"

eval "$("${PY[@]}" pins)"
echo "== pins: $NB_IMAGE"
echo "         $KRATOS_IMAGE"
echo "         $HYDRA_IMAGE"
docker pull -q "$NB_IMAGE" >/dev/null &
docker pull -q "$KRATOS_IMAGE" >/dev/null &
docker pull -q "$HYDRA_IMAGE" >/dev/null &
admin_stores_build &
# The NetBird client (netbird-client.sh) is built only when a scenario run here uses it.
if grep -l 'nbc_' "${files[@]}" >/dev/null 2>&1; then nbc_build & fi

if [[ "$FAULT" == skew ]]; then
  echo "== skew: site B's database on $IMAGE with libfaketime, ${FAULT_SKEW_SECONDS}s"
  TS_IMAGE_b="$IMAGE-faketime"
  fault_skew_image "$IMAGE" "$TS_IMAGE_b"
  ts_site_run_args() { [[ "$1" != b ]] || fault_skew_run_args; }
fi
echo "== bring up two sites"
ts_up
if [[ "$FAULT" == skew ]]; then fault_skew_verify; fi
for s in a b; do
  for db in kratos hydra; do q "$s" "$db" "CREATE EXTENSION IF NOT EXISTS spock;"; done
done
wait

# ---------------------------------------------------------------- schemas
echo "== NetBird management schema (AutoMigrate of the pinned image, each site)"
cat > "$WORK/management.json" <<'JSON'
{
  "Stuns": [{"Proto":"udp","URI":"stun:localhost:3478"}],
  "TURNConfig": {"Turns":[],"CredentialsTTL":"12h","Secret":"none"},
  "Signal": {"Proto":"http","URI":"localhost:80"},
  "Datadir": "/var/lib/netbird",
  "DataStoreEncryptionKey": "2KktuRrqu+C9aImt77zNPEdTTqe7iVQ3I2RrWQtAkkM=",
  "HttpConfig": {"Address":"0.0.0.0:80","AuthAudience":"harness","AuthIssuer":"https://harness.invalid/",
                 "AuthKeysLocation":"http://127.0.0.1:1/jwks.json","AuthUserIDClaim":"sub",
                 "IdpSignKeyRefreshEnabled": false},
  "IdpManagerConfig": {"ManagerType":"none"},
  "ReverseZone": "in-addr.arpa.",
  "StoreConfig": {"Engine":"postgres"}
}
JSON
chmod 644 "$WORK/management.json"
NB_TABLES=()
# goat_* tables are goat's ledgers, not NetBird's or Ory's: insert-only, never reset.
goat_table() { [[ "$1" == goat_* ]]; }
# Insert-only tables stay across scenarios, as the ledgers do: a trigger fired
# ALWAYS refuses their DELETE, in replica mode too. Their rows have random ids
# and replicate, so they are equal at both sites (onboardstore.ReplicatedTables).
# slot_leaves rows therefore outlive a scenario. A leaf's not_after is a year
# out, so a later scenario's free pool skips the slots earlier scenarios
# minted leaves for: a scenario asserts the slot it claimed, never a fixed idx
# after another scenario has minted.
# The X15 per-site counters and the per-site logins (network-serial/netbird.sql),
# and each site's Kratos login dates (identity-seen/kratos.sql), are goat tables
# updated in place: they go back to baseline with accounts, setup_keys, users
# and identities.
insert_only_table() {
  case "$1" in goat_network_serial_served|goat_setup_key_used|goat_user_login_seen|goat_identity_seen) return 1 ;; esac
  goat_table "$1" || [[ "$1" == operator_key_requesters || "$1" == slot_leaves || "$1" == onboard_action_outcomes || "$1" == admin_invite_uses || "$1" == recovery_code_mints || "$1" == recovery_mint_requests || "$1" == recovery_mint_approvals || "$1" == recovery_mint_request_uses ]]
}
while read -r t; do goat_table "$t" || NB_TABLES+=("$t"); done < <("${PY[@]}" tables netbird)
nb_list="'$(IFS=,; echo "${NB_TABLES[*]}" | sed "s/,/','/g")'"
for s in a b; do
  docker run -d --name "$PFX-nb-$s" --network "$NET" \
    -e NETBIRD_RUN_MIGRATIONS=true -e NETBIRD_STORE_ENGINE=postgres -e NB_DISABLE_GEOLOCATION=true \
    -e NB_STORE_ENGINE_POSTGRES_DSN="host=$PFX-$s user=postgres password=$PW dbname=netbird port=5432 sslmode=disable" \
    -v "$WORK/management.json:/etc/netbird/management.json:ro" \
    "$NB_IMAGE" management --log-file console --disable-anonymous-metrics >/dev/null
done
for s in a b; do
  have=0
  for _ in $(seq 1 90); do
    have=$(q "$s" netbird "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name IN ($nb_list);")
    [[ "$have" == "${#NB_TABLES[@]}" ]] && break
    docker inspect -f '{{.State.Running}}' "$PFX-nb-$s" | grep -q true || break
    sleep 2
  done
  if [[ "$have" != "${#NB_TABLES[@]}" ]]; then
    echo "::error::site $s: $have of ${#NB_TABLES[@]} repset tables exist after NetBird AutoMigrate"
    q "$s" netbird "SELECT 'missing: ' || t FROM unnest(ARRAY[$nb_list]) t
                    WHERE t NOT IN (SELECT table_name FROM information_schema.tables WHERE table_schema='public');"
    docker logs "$PFX-nb-$s" 2>&1 | tail -40
    exit 1
  fi
done
sleep 5  # AutoMigrate creates indexes after the tables
for s in a b; do docker logs "$PFX-nb-$s" 2>&1 | grep -iE 'version|migrat' | head -3 | sed "s/^/  nb-$s: /"; done
docker rm -fv "$PFX-nb-a" "$PFX-nb-b" >/dev/null
echo "  ${#NB_TABLES[@]} repset tables present at both sites; management stopped (writes below are SQL)"
# NetBird 0.83.0 (upstream #8426) keeps peer liveness in peer_connections and
# management_instances, both site-local (ADR 1306), and a schema it creates
# has no peers.peer_status_connected/last_seen. NB_PC is "t" on such a schema;
# nb_peer and the scenarios that write liveness branch on it, so the harness
# runs against the pinned image before and after the move.
NB_PC=$(q a netbird "SELECT to_regclass('public.peer_connections') IS NOT NULL;")
echo "  peer liveness in peer_connections: $NB_PC"

echo "== Kratos and Hydra schemas (migrate of the pinned images, each site)"
mkdir -p "$WORK/ory"
cat > "$WORK/ory/identity-schema.json" <<'JSON'
{"$id":"https://harness.test/person.schema.json","$schema":"http://json-schema.org/draft-07/schema#","title":"Person","type":"object",
 "properties":{"traits":{"type":"object","properties":{
   "email":{"type":"string","format":"email","ory.sh/kratos":{"credentials":{"password":{"identifier":true}},
            "verification":{"via":"email"},"recovery":{"via":"email"}}},
   "name":{"type":"string"}},
  "required":["email","name"],"additionalProperties":false}}}
JSON
# Kratos creates a credential entry for each schema identifier. Use only
# the WebAuthn placeholder for first enrolment; keep passwords on the default schema.
jq '."$id" = "https://harness.test/first-enrolment.schema.json" |
    .properties.traits.properties.email."ory.sh/kratos".credentials = {webauthn:{identifier:true}}' \
  "$WORK/ory/identity-schema.json" > "$WORK/ory/first-enrolment-schema.json"
cat > "$WORK/ory/kratos.yaml" <<'YAML'
version: v1.3.1
serve:
  public: { base_url: "http://127.0.0.1:4433/" }
  admin:  { base_url: "http://127.0.0.1:4434/" }
identity:
  default_schema_id: default
  schemas:
    - { id: default, url: "file:///etc/config/identity-schema.json" }
    - { id: first-enrolment, url: "file:///etc/config/first-enrolment-schema.json" }
selfservice:
  default_browser_return_url: "http://127.0.0.1:4433/"
  # haveibeenpwned off, as the fleet's kratos.yaml.j2: the check hashes with SHA-1, which the
  # FIPS image (fips140=only) refuses, so every new password would be turned down.
  # The code method only, as the fleet's kratos.yaml.j2 turns on; the link method stays off there.
  methods: { password: { enabled: true, config: { haveibeenpwned_enabled: false } }, code: { enabled: true } }
  flows:
    settings:     { ui_url: "http://127.0.0.1:4433/settings" }
    login:        { ui_url: "http://127.0.0.1:4433/login" }
    registration: { ui_url: "http://127.0.0.1:4433/register" }
    recovery:     { enabled: true, ui_url: "http://127.0.0.1:4433/recovery" }
    verification: { enabled: true, ui_url: "http://127.0.0.1:4433/verification" }
secrets:
  cookie: ["partition-harness-cookie-secret-fixture"]
  cipher: ["partitionharnesscipher32bytesxxx"]
hashers: { algorithm: bcrypt, bcrypt: { cost: 4 } }
courier: { smtp: { connection_uri: "smtps://localhost:1025/?disable_starttls=true" } }
YAML
cat > "$WORK/ory/hydra.yaml" <<'YAML'
serve: { public: { port: 4444 }, admin: { port: 4445 } }
urls:
  self: { issuer: "http://127.0.0.1:4444/" }
  consent: "http://127.0.0.1:3000/consent"
  login: "http://127.0.0.1:3000/login"
secrets: { system: ["partition-harness-hydra-system-secret"] }
oidc: { subject_identifiers: { supported_types: [public] } }
YAML
chmod -R a+rX "$WORK/ory"
for s in a b; do
  docker run --rm --network "$NET" -e DSN="postgres://postgres:$PW@$PFX-$s:5432/kratos?sslmode=disable" \
    -v "$WORK/ory:/etc/config:ro" "$KRATOS_IMAGE" migrate -c /etc/config/kratos.yaml sql -e --yes \
    >"$WORK/migrate.log" 2>&1 || { cat "$WORK/migrate.log"; exit 1; }
  docker run --rm --network "$NET" -e DSN="postgres://postgres:$PW@$PFX-$s:5432/hydra?sslmode=disable" \
    -v "$WORK/ory:/etc/config:ro" "$HYDRA_IMAGE" migrate -c /etc/config/hydra.yaml sql up -e --yes \
    >"$WORK/migrate.log" 2>&1 || { cat "$WORK/migrate.log"; exit 1; }
  # roles/ory: pre-seed the shared networks row before either service starts.
  for db in kratos hydra; do
    q "$s" "$db" "INSERT INTO networks (id, created_at, updated_at) VALUES ('$SHARED_NID', '$PRESEED_TS', '$PRESEED_TS') ON CONFLICT (id) DO NOTHING;"
  done
done
echo "  migrated; shared nid $SHARED_NID pre-seeded"

echo "== admin stores: the portal registry and the id console, each site"
admin_stores_schema

# ---------------------------------------------------------------- spock
echo "== Spock: nodes, repsets from the role defaults, revocation guard, subscriptions"
wire() { # wire <db> <repset> [sql file ...]   (the files the roles install before curating the repset)
  local db="$1" repset="$2" s t f
  shift 2
  ts_node_create "$db"
  for s in a b; do
    q "$s" "$db" "SELECT spock.repset_create('$repset');" >/dev/null
    for f in "$@"; do
      docker exec -i "$PFX-$s" psql -U postgres -d "$db" -v ON_ERROR_STOP=1 -q -c "SET client_min_messages = warning;" -f - < "$f"
    done
    while read -r t; do
      q "$s" "$db" "SELECT spock.repset_add_table('$repset', 'public.$t'::regclass, false);" >/dev/null
    done < <("${PY[@]}" tables "$db")
    local want got
    want=$("${PY[@]}" tables "$db" | wc -l | tr -d ' ')
    got=$(q "$s" "$db" "SELECT count(*) FROM spock.replication_set_table rt JOIN spock.replication_set rs ON rs.set_id = rt.set_id WHERE rs.set_name = '$repset';")
    [[ "$got" == "$want" ]] || { echo "::error::site $s $db: $repset holds $got tables, want $want"; exit 1; }
  done
  ts_sub_create "$db" "$repset"
}
# The apply notification names its tables itself: they are the role's
# netbird_mgmt tables less goat's own.
NOTIFY_SQL="$REPO/ops/postgres/spock/apply-notify/netbird.sql"
if [[ "$("${PY[@]}" tables netbird | grep -v '^goat_' | sort)" != \
      "$(sed -n '/ARRAY\[/,/\]/p' "$NOTIFY_SQL" | grep -oE "'[a-z_]+'" | tr -d "'" | sort)" ]]; then
  echo "::error::$NOTIFY_SQL lists other tables than spock_mesh_netbird_mgmt_tables less goat_*"; exit 1
fi
wire netbird netbird_mgmt "$REPO/ops/postgres/spock/revocation-guard/netbird.sql" \
                          "$REPO/ops/postgres/spock/hub-authority/netbird.sql" \
                          "$REPO/ops/postgres/spock/network-serial/netbird.sql" \
                          "$NOTIFY_SQL"
wire kratos  ory_narrow   "$REPO/ops/postgres/spock/revocation-guard/kratos.sql" \
                          "$REPO/ops/postgres/spock/identity-seen/kratos.sql" \
                          "$REPO/ops/postgres/spock/hub-authority/kratos.sql"
wire hydra   ory_narrow   "$REPO/ops/postgres/spock/revocation-guard/hydra.sql"
# Staged revocation kinds go live at a site while every peer's guard accepts
# them, as spock-mesh-peering and ory-narrow-repset reconcile them after
# installing the guard.
for s in a b; do
  peer=b; [[ "$s" == b ]] && peer=a
  live=$(q "$s" netbird "SELECT goat_revocation_kinds_reconcile(jsonb_build_array('$(q "$peer" netbird "SELECT goat_revocation_kinds_report();")'::jsonb));")
  [[ "$live" == "{netbird.hold,netbird.rebuild_hold,netbird.subject,netbird.user.role,netbird.user.role.admin,netbird.user.role.auditor,netbird.user.role.network_admin}" ]] \
    || { echo "::error::site $s: staged revocation kinds not live: $live"; exit 1; }
  live=$(q "$s" kratos "SELECT goat_revocation_kinds_reconcile(jsonb_build_array('$(q "$peer" kratos "SELECT goat_revocation_kinds_report();")'::jsonb));")
  [[ "$live" == "{kratos.identity.group,kratos.identity.rebuild_hold,kratos.sessions}" ]] \
    || { echo "::error::site $s: staged kratos revocation kinds not live: $live"; exit 1; }
  live=$(q "$s" hydra "SELECT goat_revocation_kinds_reconcile(jsonb_build_array('$(q "$peer" hydra "SELECT goat_revocation_kinds_report();")'::jsonb));")
  [[ "$live" == "{hydra.consent}" ]] \
    || { echo "::error::site $s: staged hydra revocation kinds not live: $live"; exit 1; }
done
# Both sites now hold goat_peer_provenance and goat_user_login_seen, so the
# record triggers netbird.sql creates disabled go on, as spock-mesh-peering's
# peer-provenance-backfill.yml turns them on once every peer has the tables.
for s in a b; do
  q "$s" netbird "ALTER TABLE public.peers ENABLE TRIGGER goat_peer_provenance_record;" >/dev/null
  q "$s" netbird "ALTER TABLE public.users ENABLE TRIGGER goat_user_login_seen_record;" >/dev/null
done
# Both sites hold goat_identity_seen: each seeds its rows and turns on the
# record trigger hub-authority/kratos.sql creates disabled, as
# ory-narrow-repset's identity-seen.yml does once every peer has the table.
for s in a b; do
  [[ "$(q "$s" kratos "SELECT goat_identity_seen_start();")" == started ]] \
    || { echo "::error::site $s: goat_identity_seen_start() did not start"; exit 1; }
done
admin_stores_wire
ts_wait_replicating "${DBS[@]}"
echo "  replicating: ${DBS[*]}"
# Each site's own configuration names the hub (ADR 1205 D8), never a
# replicated row: the table goat_hub_site, which the Kratos guards read, and
# the server setting goat.hub_site, both written as ory-narrow-repset writes
# them from goatnet_hub_site. Set after the subscriptions, so the scenarios
# also show that running apply workers read them (the setting after a reload).
# The hub epoch (goatnet_hub_epoch, 128 bits of random hex, new at every hub
# move) the same way: the portal registry's re-stamps of a slot's enrolment
# record carry it (schema version 10). One value per run, at both sites.
HUB_EPOCH="$(openssl rand -hex 16)"
for s in a b; do
  q "$s" kratos "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) VALUES ('site_a');" >/dev/null
  printf '%s\n' "SET goat.hub_site = '';" "ALTER SYSTEM SET goat.hub_site = 'site_a';" \
    "SET goat.hub_epoch = '';" "ALTER SYSTEM SET goat.hub_epoch = '$HUB_EPOCH';" "SELECT pg_reload_conf();" \
    | docker exec -i "$PFX-$s" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q >/dev/null
  [[ "$(q "$s" kratos "SELECT goat_hub_name();")" == site_a ]] \
    || { echo "::error::$PFX-$s does not read goat_hub_site"; exit 1; }
done
# The offboard's Kratos revoke calls goat_revoke_identity as
# goat_identity_revoker, which each site gives a login of its own, as
# ory-narrow-repset does; admin_stores_apply_revokes connects with it.
KRATOS_REVOKER_PW="$(openssl rand -hex 32)"
for s in a b; do
  printf "ALTER ROLE goat_identity_revoker LOGIN PASSWORD '%s';\n" "$KRATOS_REVOKER_PW" \
    | docker exec -i "$PFX-$s" psql -X -U postgres -d kratos -v ON_ERROR_STOP=1 -q >/dev/null
done
echo "  goat_hub_site = site_a at both sites"
if [[ "$PLANT" == skip-hub-check ]]; then
  # The planted defect: the hub check answers yes for every node.
  for s in a b; do
    q "$s" kratos "CREATE OR REPLACE FUNCTION goat_is_hub_node(node text) RETURNS boolean
                   LANGUAGE sql STABLE SET search_path = pg_catalog, public AS \$\$ SELECT true \$\$;" >/dev/null
    [[ "$(q "$s" kratos "SELECT goat_is_hub_node('site_b');")" == t ]] \
      || { echo "::error::$PFX-$s: the planted hub check did not take"; exit 1; }
  done
  echo "  planted: goat_is_hub_node is true for every node at both sites"
fi
# The portal registry reads the hub and this site's name only from the record
# the installer keeps in its database (ops/goat-zenoh-portal/installer/hub.sql),
# written here as the goat-zenoh-portal-store role writes it
# (tasks/hub-record.yml).
for s in a b; do
  { cat "$HERE/../../../../goat-zenoh-portal/installer/hub.sql"
    printf '%s\n' "BEGIN;" "DELETE FROM goat_installer.hub;" \
      "INSERT INTO goat_installer.hub (site, epoch) VALUES ('site_a', '$HUB_EPOCH');" \
      "DELETE FROM goat_installer.site;" "INSERT INTO goat_installer.site (name) VALUES ('site_$s');" "COMMIT;"
  } | docker exec -i "$PFX-$s" psql -U postgres -d portal_registry -v ON_ERROR_STOP=1 -q >/dev/null
  [[ "$(q "$s" portal_registry "SELECT portal_hub_site() || '/' || portal_site();")" == "site_a/site_$s" ]] \
    || { echo "::error::$PFX-$s: the portal registry does not read the recorded hub and site"; exit 1; }
done
echo "  portal registry: hub site_a and each site's name recorded at both sites"

# Every site's slots have confirmed the other's current WAL, twice: once for
# the writes, once for what the guard's re-apply triggers wrote on arrival.
# A failed wait prints sync_diag and returns 1. With --all (the cleanup after a
# failed scenario) every wait still runs, sync_diag prints at the first failure
# only, and the status is 1 if any wait failed.
sync_all() {
  local db s keep_going="" failed=0
  [[ "${1:-}" == --all ]] && keep_going=1
  for _ in 1 2; do
    for db in "${DBS[@]}"; do
      for s in a b; do
        q "$s" "$db" "SET statement_timeout = '90s'; SELECT spock.wait_slot_confirm_lsn(NULL, NULL);" >/dev/null && continue
        [[ "$failed" == 1 ]] || sync_diag "$s" "$db"
        failed=1
        [[ -n "$keep_going" ]] || return 1
      done
    done
  done
  return "$failed"
}

# heal_wait: after a heal, until both subscriptions replicate and every slot
# confirms. With no fault, one try, as before. Under a fault (ADR 1322) the
# link can come back slowly (under oneway, a dropped connection resumes on TCP's
# retransmission backoff), so it keeps trying, quietly, up to
# HARNESS_FAULT_HEAL_CEILING seconds (default 600) after the heal, then once
# more with the diagnostics; the seconds it took are the scenario's convergence
# time, which HARNESS_CONVERGE_BOUND judges.
heal_wait() {
  if [[ "$FAULT" == none ]]; then ts_wait_replicating "${DBS[@]}" && sync_all; return; fi
  local t0 ceiling="${HARNESS_FAULT_HEAL_CEILING:-600}"
  t0=$(date +%s)
  while (( $(date +%s) - t0 < ceiling )); do
    if ts_wait_replicating "${DBS[@]}" >/dev/null 2>&1 && sync_all 2>/dev/null; then return 0; fi
  done
  ts_wait_replicating "${DBS[@]}" && sync_all
}

# sync_diag <site> <db>: when a sync_all wait fails, prints each node's slots,
# each database's subscriptions and the tail of each node's log to stderr, so
# the failed job shows which slot did not confirm. Subscriptions are shown
# without provider_dsn (it holds the password); log lines that could carry a
# credential are left out whole, and connection lines (log_connections, many
# of them this function's own queries) are left out so the tail shows Spock.
sync_diag() { # sync_diag <site> <db> [what failed; default: sync_all's wait]
  local s db what="${3:-}"
  [[ -n "$what" ]] || what="sync_all: the wait for $1's slots to confirm in database $2 failed"
  {
    echo "::error::$what; replication state follows"
    for s in a b; do
      echo "---- $s: pg_replication_slots (slot|database|active|active_pid|restart_lsn|confirmed_flush_lsn|behind_bytes|wal_status)"
      q "$s" postgres "SELECT slot_name, database, active, active_pid, restart_lsn, confirmed_flush_lsn,
          pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn) AS behind_bytes, wal_status
          FROM pg_replication_slots ORDER BY slot_name;" || true
      for db in "${DBS[@]}"; do
        echo "---- $s $db: spock.sub_show_status (subscription|status|provider_node|slot|replication_sets|forward_origins)"
        q "$s" "$db" "SELECT subscription_name, status, provider_node, slot_name, replication_sets, forward_origins
            FROM spock.sub_show_status() ORDER BY subscription_name;" || true
      done
      echo "---- $s: docker logs (last 80 lines without connection lines; lines naming a credential left out)"
      docker logs --timestamps --tail 2000 "$PFX-$s" 2>&1 \
        | grep -vE 'LOG:  (connection (received|authenticated|authorized)|replication connection authorized|disconnection):' \
        | grep -viE 'passw|secret|token|dsn|postgres(ql)?://|STATEMENT:' | grep -vF -e "$PW" -e "${KRATOS_REVOKER_PW:-$PW}" | tail -80 || true
    done
  } >&2
}

echo "== Kratos at both sites, Hydra at the hub (A)"
for s in a b; do
  port="KRATOS_ADMIN_$s"
  ts_run_published "${!port}" docker run -d --name "$PFX-kratos-$s" --network "$NET" -p "127.0.0.1:${!port}:4434" \
    -e DSN="postgres://postgres:$PW@$PFX-$s:5432/kratos?sslmode=disable" \
    -v "$WORK/ory:/etc/config:ro" "$KRATOS_IMAGE" serve -c /etc/config/kratos.yaml --dev >/dev/null
done
ts_run_published "$HYDRA_ADMIN" docker run -d --name "$PFX-hydra-a" --network "$NET" -p "127.0.0.1:$HYDRA_ADMIN:4445" \
  -e DSN="postgres://postgres:$PW@$PFX-a:5432/hydra?sslmode=disable" \
  -v "$WORK/ory:/etc/config:ro" "$HYDRA_IMAGE" serve -c /etc/config/hydra.yaml all --dev >/dev/null
for url in "http://127.0.0.1:$KRATOS_ADMIN_a/admin/health/ready" "http://127.0.0.1:$KRATOS_ADMIN_b/admin/health/ready" \
           "http://127.0.0.1:$HYDRA_ADMIN/health/ready"; do
  for _ in $(seq 1 60); do curl -fs -o /dev/null "$url" && break; sleep 1; done
  curl -fsS -o /dev/null "$url" || { echo "::error::$url not ready"; for c in "$PFX-kratos-a" "$PFX-kratos-b" "$PFX-hydra-a"; do docker logs "$c" 2>&1 | tail -20; done; exit 1; }
done
echo "  ready"

# ---------------------------------------------------------------- helpers for scenarios
nb() { q "$1" netbird "$2"; }
kr() { q "$1" kratos "$2"; }
hy() { q "$1" hydra "$2"; }
xid() { openssl rand -hex 10; }  # not tr|head: tr dies of SIGPIPE, which pipefail turns into a failed step
kapi() { # kapi <site> <METHOD> <path> [json]
  local port="KRATOS_ADMIN_$1"
  curl -fsS -X "$2" "http://127.0.0.1:${!port}$3" -H 'Content-Type: application/json' ${4:+-d "$4"}
}
hapi() { # hapi <METHOD> <path> [json]   (Hydra runs at the hub only)
  curl -fsS -X "$1" "http://127.0.0.1:$HYDRA_ADMIN$2" -H 'Content-Type: application/json' ${3:+-d "$3"}
}
kratos_create() { # kratos_create <site> <email> <name> [metadata_public json] [schema] -> prints the identity id
  local id own
  id=$(kapi "$1" POST /admin/identities "$(jq -cn --arg e "$2" --arg n "$3" --argjson m "${4:-null}" \
    --arg schema "${5:-default}" \
    '{schema_id:$schema, traits:{email:$e, name:$n}} +
     (if $m then {metadata_public:$m} else {} end) +
     (if $schema == "first-enrolment" then {} else
        {credentials:{password:{config:{password:"harness-Passw0rd-not-secret"}}}}
      end)')" | jq -r .id)
  # The store stamps the creating site (goat_owner_stamp); a create without it is a broken harness.
  own=$(kr "$1" "SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$id';")
  [[ "$own" == "site_$1" ]] || { echo "kratos_create: identity $id at site_$1 has owner_site '$own'" >&2; return 1; }
  echo "$id"
}
# The hub-only Ory tools read their site's record only from the mgmt host's
# Postgres, the container postgres-a (ops/ansible/roles/ory/files/ory-site-is-hub.sh).
# ory_pg_path <site> prints a PATH whose docker sends postgres-a to that
# site's container and everything else to the real docker.
ory_pg_path() {
  local d="$WORK/ory-pg-$1" real
  real="$(command -v docker)"
  if [[ ! -x "$d/docker" ]]; then
    mkdir -p "$d"
    printf '%s\n' '#!/usr/bin/env bash' 'args=()' \
      "for a in \"\$@\"; do [[ \"\$a\" == postgres-a ]] && a='$PFX-$1'; args+=(\"\$a\"); done" \
      "exec '$real' \"\${args[@]}\"" > "$d/docker"
    chmod 755 "$d/docker"
  fi
  echo "$d:$PATH"
}
kname() { kr "$1" "SELECT traits->>'name' FROM identities WHERE id='$2';"; }
pa_admin() { # pa_admin <site> <identity id>  -> yes|no: metadata_public.groups holds PLATFORM-ADMIN
  kr "$1" "SELECT CASE WHEN coalesce(metadata_public->'groups', '[]'::jsonb) ? 'PLATFORM-ADMIN' THEN 'yes' ELSE 'no' END
             FROM identities WHERE id = '$2';"
}

# Hub directives (ADR 1205). Site A is the hub. The applier is the script the
# spock-hub-directives role installs, run here against one site.
HUB=site_a
DIRECTIVES_SH="$REPO/ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh"
# The NetBird API token the applier carries out netbird_push with: a service
# user's personal access token, written at A in the baseline (its rows
# replicate), in a file only this user reads, as the role writes the site's
# token.
NB_TOKEN_FILE="$WORK/netbird-api-token"
python3 -I - "$NB_TOKEN_FILE" <<'PY'
import base64, hashlib, secrets, string, sys, zlib
alnum = string.digits + string.ascii_uppercase + string.ascii_lowercase  # NetBird's base62 alphabet
secret = "".join(secrets.choice(alnum) for _ in range(30))
n, enc = zlib.crc32(secret.encode()), ""
while n:
    n, r = divmod(n, 62)
    enc = alnum[r] + enc
token = "nbp_" + secret + enc.rjust(6, "0")
with open(sys.argv[1], "w") as f:
    f.write(token)
with open(sys.argv[1] + ".hash", "w") as f:
    f.write(base64.b64encode(hashlib.sha256(token.encode()).digest()).decode())
PY
chmod 600 "$NB_TOKEN_FILE"
for s in a b; do
  kport="KRATOS_ADMIN_$s"
  nport="NBC_PORT_$s"
  cat > "$WORK/directives-$s.env" <<ENV
HUB_DIRECTIVES_SITE=site_$s
HUB_DIRECTIVES_HUB=$HUB
HUB_DIRECTIVES_DBS="${DBS[*]}"
HUB_DIRECTIVES_KRATOS=http://127.0.0.1:${!kport}
HUB_DIRECTIVES_NETBIRD=http://127.0.0.1:${!nport}
HUB_DIRECTIVES_NETBIRD_TOKEN_FILE=$NB_TOKEN_FILE
HUB_DIRECTIVES_TEXTFILE=
HUB_DIRECTIVES_POSTGRES=$PFX-$s
HUB_DIRECTIVES_OWNER_REASSERT=true
HUB_DIRECTIVES_PORTAL_DB=portal_registry
ENV
done
directive() { # directive <site> <kind> <subject> [body json]  -> prints the directive id
  local body="${4:-}"
  [[ -n "$body" ]] || body='{}'
  nb "$1" "INSERT INTO goat_hub_directives (kind, subject, body, actor)
           VALUES ('$2', '$3', '$body'::jsonb, 'harness') RETURNING id;"
}
apply_directives() { # apply_directives <site>
  HUB_DIRECTIVES_ENV_FILE="$WORK/directives-$1.env" bash "$DIRECTIVES_SH" | sed "s/^/      [$1] /"
}
verdict() { # verdict <site> <directive id>
  nb "$1" "SELECT verdict || ' ' || coalesce(origin, '-') FROM goat_hub_directive_applied WHERE id = '$2';"
}
nb_mint_key() { # nb_mint_key <site> <id> <name>   NetBird SaveSetupKey
  nb "$1" "INSERT INTO setup_keys (id, account_id, key, key_secret, name, type, created_at, expires_at, updated_at,
                                   revoked, used_times, auto_groups, usage_limit, ephemeral, allow_extra_dns_labels)
           VALUES ('$2', '$ACCT', encode(sha256(random()::text::bytea), 'base64'), 'HARN****', '$3', 'one-off',
                   now(), now() + interval '1 day', now(), false, 0, '[]', 1, false, false);"
}
nb_peer() { # nb_peer <site> <id> <name>   a registered peer (AddPeer)
  if [[ "$NB_PC" == t ]]; then
    # AddPeer writes the peer and, in the same transaction, its site-local
    # liveness record (no instance holds it yet).
    nb "$1" "BEGIN;
             INSERT INTO peers (id, account_id, key, name, dns_label, user_id, created_at, peer_status_login_expired)
             VALUES ('$2', '$ACCT', encode(sha256(random()::text::bytea), 'base64'), '$3', '$3', '', now(), false);
             INSERT INTO peer_connections (peer_id, account_id, instance_id, session_started_at, last_seen)
             VALUES ('$2', '$ACCT', NULL, 0, now());
             COMMIT;"
  else
    nb "$1" "INSERT INTO peers (id, account_id, key, name, dns_label, user_id, created_at, peer_status_connected,
                                peer_status_login_expired, peer_status_last_seen)
             VALUES ('$2', '$ACCT', encode(sha256(random()::text::bytea), 'base64'), '$3', '$3', '', now(), false, false, now());"
  fi
}
FAILF=""
ok()   { echo "    ok    $*"; }
fail() { echo "    FAIL  $*"; echo "$*" >> "$FAILF"; }
expect_eq() { # expect_eq <what> <got> <want>
  if [[ "$2" == "$3" ]]; then ok "$1 = $3"; else fail "$1: got '$2', want '$3'"; fi
}

clear_logs() {
  local db s
  for db in "${DBS[@]}"; do for s in a b; do
    q "$s" "$db" "DELETE FROM spock.exception_log; DELETE FROM spock.resolutions;" >/dev/null
  done; done
}
dump_logs() { # dump_logs <file>
  local db s
  : > "$1"
  for s in a b; do for db in "${DBS[@]}"; do
    echo "$s $db exception $(q "$s" "$db" "SELECT coalesce(json_agg(to_jsonb(e)), '[]') FROM spock.exception_log e;")" >> "$1"
    echo "$s $db resolution $(q "$s" "$db" "SELECT coalesce(json_agg(to_jsonb(r)), '[]') FROM spock.resolutions r;")" >> "$1"
  done; done
}

# Common condition 1: the drift-watch role's own compare, over every table
# the repsets declare.
export HARNESS_PG_PW="$PW"
"${PY[@]}" drift-env "$WORK/drift.env" "$TS_PORT_a" "$TS_PORT_b" HARNESS_PG_PW
DRIFT_SH="$REPO/ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh"
drift_lost() { # drift_lost <peer> <db> <table>  -> rows drift-watch reports last-write-wins replaced there
  SPOCK_DRIFT_ENV_FILE="$WORK/drift.env" bash "$DRIFT_SH" >/dev/null 2>"$WORK/drift.err" || true
  { grep -E "^spock_ace_lww_lost_rows\{[^}]*peer=\"$1\",db=\"$2\",table=\"$3\"\} " "$WORK/drift.prom" || true; } \
    | awk '{s += $NF} END {print s + 0}'
}
drift_check() { # drift_check <label>  -> fail() per drifting table, with the differing rows
  local rc=0 line db tab
  SPOCK_DRIFT_ENV_FILE="$WORK/drift.env" bash "$DRIFT_SH" >/dev/null 2>"$WORK/drift.err" || rc=$?
  if [[ "$rc" != 0 ]]; then fail "$1: drift-watch exited $rc: $(tr '\n' ' ' < "$WORK/drift.err")"; return; fi
  local n=0
  while read -r line; do
    db=$(sed -E 's/.*db="([^"]+)".*/\1/' <<<"$line")
    tab=$(sed -E 's#.*table_pair="[^/]+/([^"]+)".*#\1#' <<<"$line")
    fail "$1: drift-watch: $db.$tab differs between the sites"
    diff <(q a "$db" "SELECT t::text FROM \"$tab\" t ORDER BY 1;") \
         <(q b "$db" "SELECT t::text FROM \"$tab\" t ORDER BY 1;") | head -8 | sed 's/^/          /' || true
    n=$((n+1))
  done < <(grep '^spock_ace_drift_rows' "$WORK/drift.prom" | grep -v ' 0$' || true)
  if [[ "$n" == 0 ]]; then ok "$1: drift-watch equal on $(grep -c '^spock_ace_drift_rows' "$WORK/drift.prom") replicated tables"; fi
}

# Common condition 3: nothing issued to two subjects.
unique_check() {
  local s
  for s in a b; do
    expect_eq "$s: setup key secrets on two keys" "$(nb "$s" "SELECT count(*) FROM (SELECT key FROM setup_keys GROUP BY key HAVING count(*) > 1) d;")" 0
    expect_eq "$s: tokens on two token rows"     "$(nb "$s" "SELECT count(*) FROM (SELECT hashed_token FROM personal_access_tokens GROUP BY 1 HAVING count(*) > 1) d;")" 0
    expect_eq "$s: peer keys on two peers"       "$(nb "$s" "SELECT count(*) FROM (SELECT key FROM peers WHERE key <> '' GROUP BY key HAVING count(*) > 1) d;")" 0
    expect_eq "$s: emails on two active identities" \
      "$(kr "$s" "SELECT count(*) FROM (SELECT lower(traits->>'email') FROM identities WHERE state = 'active' GROUP BY 1 HAVING count(*) > 1) d;")" 0
  done
  local map="SELECT coalesce(string_agg(ci.identifier || '=' || c.identity_id, ',' ORDER BY ci.identifier), '')
               FROM identity_credential_identifiers ci JOIN identity_credentials c ON c.id = ci.identity_credential_id;"
  expect_eq "login identifiers resolve to the same identity at both sites" "$(kr a "$map" | md5sum)" "$(kr b "$map" | md5sum)"
}

# ---------------------------------------------------------------- baseline
echo "== seed the shared NetBird account at A"
nb a "INSERT INTO accounts (id, created_by, created_at, domain, domain_category, is_domain_primary_account,
                            network_identifier, network_net, network_serial)
      VALUES ('$ACCT', 'harness', now(), 'harness.test', 'private', true, 'harness-net',
              '{\"IP\":\"100.64.0.0\",\"Mask\":\"//8AAA==\"}', 0);"
# The service user and token the hub directives applier calls management as.
# Every column management's account load scans (sql_store.go, the users
# query) is set: integration_ref_id is read into an int and cannot be NULL.
# Name and email are empty: management decrypts a non-empty one with its
# store encryption key, and a plaintext value fails every login.
nb a "INSERT INTO users (id, account_id, role, is_service_user, non_deletable, service_user_name,
                         auto_groups, blocked, pending_approval, created_at, issued,
                         integration_ref_id, integration_ref_integration_type, email, name)
      VALUES ('harness-directives', '$ACCT', 'admin', true, false, 'harness-directives', '[]', false, false, now(), 'api',
              0, '', '', '');
      INSERT INTO personal_access_tokens (id, user_id, name, hashed_token, expiration_date, created_by, created_at)
      VALUES ('harness-directives', 'harness-directives', 'harness-directives', '$(cat "$NB_TOKEN_FILE.hash")',
              now() + interval '1 day', 'harness-directives', now());"
admin_stores_seed
sync_all
admin_stores_check_proxy
FAILF="$WORK/baseline.fail"; : > "$FAILF"
echo "== baseline (before any scenario)"
drift_check baseline
if [[ -s "$FAILF" ]]; then
  echo "::error::the two sites differ before any scenario ran; the harness cannot attribute drift"
  exit 1
fi

# Scenarios leave rows behind, and one that diverges would make every later
# one fail on its drift. After each scenario, both sites go back to the rows
# they held at baseline, the tables a store keeps at each site included
# (harness.py reset-tables). The revocation ledgers, the operator-key filer
# table, the portal's slot leaves (whose guard refuses a delete) and the
# console's release outcomes are insert-only and keep every row; no scenario
# reuses an id.
snapshot_baseline() {
  local s db t
  for s in a b; do for db in "${DBS[@]}"; do
    q "$s" "$db" "CREATE SCHEMA harness_baseline;"
    while read -r t; do
      insert_only_table "$t" && continue
      q "$s" "$db" "CREATE TABLE harness_baseline.\"$t\" AS SELECT * FROM public.\"$t\";"
    done < <("${PY[@]}" reset-tables "$db")
  done; done
}
reset_to_baseline() {
  local s db t sql
  for s in a b; do for db in "${DBS[@]}"; do
    sql="SET session_replication_role = replica;"
    while read -r t; do
      insert_only_table "$t" && continue
      sql+=" DELETE FROM public.\"$t\" x WHERE NOT EXISTS (SELECT 1 FROM harness_baseline.\"$t\" b WHERE b::text = x::text);"
      sql+=" INSERT INTO public.\"$t\" SELECT * FROM harness_baseline.\"$t\" b WHERE NOT EXISTS (SELECT 1 FROM public.\"$t\" x WHERE x::text = b::text);"
    done < <("${PY[@]}" reset-tables "$db")
    q "$s" "$db" "$sql" >/dev/null
  done; done
  sync_all
}
snapshot_baseline

# ---------------------------------------------------------------- scenarios
run_scenario() { # run_scenario <file>
  local f="$1" name; name="$(basename "$f" .sh)"
  FAILF="$WORK/$name.fail"; : > "$FAILF"
  SCRATCH="$WORK/$name.d"; mkdir -p "$SCRATCH"; : > "$SCRATCH/expect"
  LOGDUMP="$WORK/$name.logs"
  echo "== $name"
  local cut_only; cut_only="$(cut_only_reason "$f")"
  if [[ "$MODE" == delay && -n "$cut_only" ]]; then
    echo "    not run in delay mode: cut only: $cut_only"
    printf '%s\tNOT RUN\tcut only: %s\n' "$name" "$cut_only" >> "$RESULTS"
    return 0
  fi
  clear_logs
  if [[ "$FAULT" == loss ]]; then fault_loss_on; fi
  local rc=0
  # A subshell on the left of || runs with errexit off, so a failing step
  # would be ignored; run it plainly and read its status instead.
  set +e
  (
    set -euo pipefail
    # shellcheck disable=SC1090
    source "$f"
    printf '%s\n' "${EXPECT:-}" > "$SCRATCH/expect"
    if declare -F seed >/dev/null; then seed; sync_all; fi
    if [[ "$MODE" == delay ]]; then rd_delay "$DELAY" "${DBS[@]}"; t0=$(date +%s)
    elif [[ "$FAULT" == oneway ]]; then fault_oneway_on
    else ts_cut "${DBS[@]}"; fi
    if declare -F write_a >/dev/null; then write_a; fi
    if declare -F write_b >/dev/null; then write_b; fi
    if [[ "$FAULT" == kill ]]; then
      fault_kill "$FAULT_SITE"
      if declare -F after_kill >/dev/null; then after_kill "$FAULT_SITE"; fi
    fi
    if [[ "$MODE" == delay ]]; then
      took=$(( $(date +%s) - t0 ))
      if (( took >= DELAY )); then
        fail "the writes took ${took}s, not inside the ${DELAY}s delay: raise HARNESS_DELAY_SECONDS"
      fi
      rd_clear "${DBS[@]}"
    elif [[ "$FAULT" == oneway ]]; then
      fault_oneway_off
    else
      ts_heal "${DBS[@]}"
    fi
    t_heal=$(date +%s)
    heal_wait
    printf '%s\t%s\n' "$name" "$(( $(date +%s) - t_heal ))" >> "$CONVERGE"
    if declare -F after_heal >/dev/null; then after_heal; sync_all; fi
    # One tick of each site's directives timer, as after any heal: it
    # decides what is pending and re-issues the identities a site queued
    # (the owner's re-assert, island-mode-write-inventory.md section 11).
    apply_directives a || true; apply_directives b || true; sync_all
    dump_logs "$LOGDUMP"
    check
  )
  rc=$?
  set -e
  if [[ "$FAULT" == loss ]]; then fault_loss_off; fi
  # Steps that stopped before the heal leave the one-way drop on; the waits
  # below need the link.
  if [[ "$rc" != 0 && "$FAULT" == oneway ]]; then fault_oneway_off >/dev/null 2>&1 || true; fi
  local took; took="$(awk -F'\t' -v n="$name" '$1 == n { t = $2 } END { print t }' "$CONVERGE")"
  if [[ -z "$took" ]]; then
    printf '%s\t\n' "$name" >> "$CONVERGE"
  elif [[ -n "$CONVERGE_BOUND" ]] && (( took > CONVERGE_BOUND )); then
    fail "converged ${took}s after the heal, over the ${CONVERGE_BOUND}s bound"
  else
    echo "    converged ${took}s after the heal"
  fi
  # A scenario's NetBird management and peers stop before the common
  # conditions are read, so nothing they write lands after the compare.
  if nbc_active; then nbc_down; sync_all; fi
  if [[ "$rc" != 0 ]]; then
    fail "harness error: the scenario's steps exited $rc"
    if [[ "$MODE" == delay ]]; then RD_SETTLE_QUIET=1 rd_clear "${DBS[@]}" 2>/dev/null || true; fi
    ts_heal "${DBS[@]}" 2>/dev/null || true
    if [[ "$FAULT" == oneway ]]; then fault_oneway_off >/dev/null 2>&1 || true; fi
    ts_wait_replicating "${DBS[@]}" || true
    sync_all --all || true
    [[ -f "$LOGDUMP" ]] || dump_logs "$LOGDUMP"
  fi
  drift_check "$name"
  if "${PY[@]}" account "$SCRATCH/expect" "$LOGDUMP" > "$WORK/account.out"; then
    ok "every exception_log / resolutions row is in the scenario's expected set"
  else
    fail "spock.exception_log / spock.resolutions rows outside the expected set"
    cat "$WORK/account.out"
  fi
  unique_check
  reset_to_baseline
  if [[ -s "$FAILF" ]]; then
    printf '%s\tFAIL\t%s\n' "$name" "$(head -1 "$FAILF")" >> "$RESULTS"
    [[ -z "$FAILS" ]] || awk -v n="$name" '{ print n "\t" $0 }' "$FAILF" >> "$FAILS"
  else
    printf '%s\tPASS\t\n' "$name" >> "$RESULTS"
  fi
}

for f in "${files[@]}"; do run_scenario "$f"; done

# Soak (SOAK_SECONDS > 0): run the same scenarios again, each pass with fresh
# ids, until the time is spent. A scenario that fails in any pass, other than
# one listed in expected-failing.tsv, fails the soak.
if [[ "${SOAK_SECONDS:-0}" -gt 0 ]]; then
  end=$(( $(date +%s) + SOAK_SECONDS )); pass=1
  cp "$RESULTS" "$WORK/soak-all.tsv"
  while (( $(date +%s) < end )); do
    pass=$((pass+1)); RUN="$(date +%s)$pass"
    echo "== soak pass $pass ($(( end - $(date +%s) ))s left)"
    : > "$RESULTS"
    for f in "${files[@]}"; do run_scenario "$f"; done
    cat "$RESULTS" >> "$WORK/soak-all.tsv"
  done
  echo "== soak: $pass passes"
  bad=0
  while IFS=$'\t' read -r n st why; do
    [[ "$st" == FAIL ]] || continue
    grep -q "^$n"$'\t' scenarios/expected-failing.tsv && continue
    echo "  FAIL $n: $why"; bad=$((bad+1))
  done < "$WORK/soak-all.tsv"
  awk -F'\t' '{c[$1" "$2]++} END {for (k in c) print "  " k, c[k]}' "$WORK/soak-all.tsv" | sort
  [[ -z "${SOAK_RESULTS:-}" ]] || cp "$WORK/soak-all.tsv" "$SOAK_RESULTS"
  if (( bad > 0 )); then echo "== soak: $bad unexpected failure(s)"; exit 1; fi
  echo "== soak: ok"
fi

rc=0
"${PY[@]}" coverage "$RESULTS" || rc=$?
# A self-test is outside inventory §10, so the coverage gate does not read its
# result: each one run is reported here, and one that failed fails the run.
for f in "${files[@]}"; do
  [[ "$f" == scenarios/* ]] && continue
  n="$(basename "$f" .sh)"
  st="$(awk -F'\t' -v n="$n" '$1 == n { print $2 }' "$RESULTS" | sort -u | paste -sd, -)"
  echo "== self-test $n: ${st:-NOT RUN}"
  [[ "$st" == PASS ]] || rc=1
done
exit "$rc"
