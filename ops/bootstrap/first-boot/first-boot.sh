#!/usr/bin/env bash
# Block 68 first-boot.sh — runs once on a freshly-flashed image.
#
# Reads USB userdata.yml (non-secret params), prompts on serial console
# for per-profile secrets, assembles .envrc.local + group_vars overlay,
# invokes site-bootstrap.yml against localhost.
#
# Spec:    docs/project/block-68a-config-input-spike.md
# Design:  docs/design/rapid-site-bringup.md §4
# Re-run:  --force to bypass the completion marker; default is no-op
#          if /var/lib/goat/first-boot-state.json says complete.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/goat/repo}"
STATE_DIR=/var/lib/goat
STATE_FILE="$STATE_DIR/first-boot-state.json"
LOG_DIR=/var/log/goat
JSONL="$LOG_DIR/first-boot.jsonl"
ENVRC=/etc/goat/.envrc.local
SCHEMA="$REPO_ROOT/ops/bootstrap/first-boot/userdata-schema.yml"

FORCE=0
if [[ "${1:-}" == "--force" ]]; then FORCE=1; fi

mkdir -p "$STATE_DIR" "$LOG_DIR" "$(dirname "$ENVRC")"

emit() {
  # emit <phase> <status> [<extra-json>]
  local phase=$1 status=$2 extra=${3:-"{}"}
  local now ts_unix
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  ts_unix=$(date +%s)
  printf '{"ts":"%s","ts_unix":%s,"phase":"%s","status":"%s","extra":%s}\n' \
    "$now" "$ts_unix" "$phase" "$status" "$extra" >> "$JSONL"
}

die() {
  emit "first-boot.fail" "fail" "{\"reason\":\"$1\"}"
  echo "first-boot.sh: $1" >&2
  echo "" >&2
  echo "Dropping to login shell so you can triage." >&2
  exit 1
}

# -- Re-run guard --------------------------------------------------------
if [[ -f "$STATE_FILE" ]] && [[ $FORCE -eq 0 ]]; then
  if grep -q '"complete":[[:space:]]*true' "$STATE_FILE" 2>/dev/null; then
    emit "first-boot.skip" "ok" '{"reason":"already-complete"}'
    echo "first-boot.sh: already complete; pass --force to re-run." >&2
    exit 0
  fi
fi

emit "first-boot.start" "ok"

# -- Phase 1: find USB userdata ------------------------------------------
emit "first-boot.userdata-read" "start"
USERDATA=""
for _ in $(seq 1 12); do  # ~60s wait window
  for dev in /dev/sd[a-z]*1 /dev/disk/by-label/*; do
    [[ -b "$dev" ]] || continue
    mnt=$(mktemp -d)
    if mount -o ro "$dev" "$mnt" 2>/dev/null; then
      if [[ -f "$mnt/userdata.yml" ]]; then
        cp "$mnt/userdata.yml" /tmp/userdata.yml
        umount "$mnt"
        rmdir "$mnt"
        USERDATA=/tmp/userdata.yml
        break 2
      fi
      umount "$mnt"
    fi
    rmdir "$mnt"
  done
  sleep 5
done

[[ -n "$USERDATA" ]] || die "no USB stick with userdata.yml found after 60s"
emit "first-boot.userdata-read" "ok" "{\"path\":\"$USERDATA\"}"

# -- Phase 2: schema validate --------------------------------------------
emit "first-boot.userdata-validate" "start"
command -v yq >/dev/null || die "yq not installed in image (build error)"
command -v check-jsonschema >/dev/null \
  || die "check-jsonschema not installed in image (build error)"

# Convert YAML to JSON for the validator. Both yq + check-jsonschema
# pre-installed at image-build time.
yq -o=json "$USERDATA" > /tmp/userdata.json \
  || die "userdata.yml is not valid YAML"
yq -o=json "$SCHEMA" > /tmp/schema.json
check-jsonschema --schemafile /tmp/schema.json /tmp/userdata.json \
  || die "userdata.yml failed schema validation; see prior output"
emit "first-boot.userdata-validate" "ok"

# -- Extract userdata fields ---------------------------------------------
SITE_ID=$(yq -r '.site_id' "$USERDATA")
PROFILE=$(yq -r '.mgmt_stack_profile' "$USERDATA")
INVENTORY_NAME=$(yq -r '.inventory_name' "$USERDATA")
ROLE=$(yq -r '.router_role // ""' "$USERDATA")
SCENARIO=$(yq -r '.scenario' "$USERDATA")
HW_CLASS=$(yq -r '.hardware_class' "$USERDATA")
WG_ENDPOINT=$(yq -r '.wg_cp0_endpoint' "$USERDATA")
WG_PUBKEY=$(yq -r '.wg_cp0_relay_pubkey' "$USERDATA")
PEER_API=$(yq -r '.peer_site_mgmt_api // ""' "$USERDATA")
PEER_PG=$(yq -r '.peer_site_pg_endpoint // ""' "$USERDATA")

SITE_UPPER=$(echo "$SITE_ID" | tr '[:lower:]-' '[:upper:]_')

# -- This host in the inventory ------------------------------------------
# Every play but the first targets the site's group. A name outside that group
# would leave those plays out and still succeed, so it is refused here, before
# anybody types a secret.
INVENTORY=(-i inventory/hosts.ini -i inventory/mgmt-hosts.ini)
SITE_GROUP="${SITE_ID//-/_}_hosts"
emit "first-boot.inventory-name" "start"
MEMBERS=$(cd "$REPO_ROOT/ops/ansible" \
  && ansible "$SITE_GROUP" "${INVENTORY[@]}" --list-hosts) \
  || die "the inventory in $REPO_ROOT/ops/ansible/inventory cannot be read"
MEMBERS=$(awk 'NR > 1 { print $1 }' <<< "$MEMBERS")
grep -qxF -- "$INVENTORY_NAME" <<< "$MEMBERS" \
  || die "inventory_name $INVENTORY_NAME is not a host of group $SITE_GROUP, which holds: ${MEMBERS//$'\n'/ }"
emit "first-boot.inventory-name" "ok"

# -- Phase 3: serial-console secrets prompt ------------------------------
emit "first-boot.serial-prompt" "start" '{"clock":"paused"}'
echo ""
echo "=========================================================="
echo " Block 68 rapid-bringup — secrets prompt"
echo "=========================================================="
echo " Site:     $SITE_ID  (profile=$PROFILE, role=${ROLE:-none})"
echo " Scenario: $SCENARIO"
echo " Hardware: $HW_CLASS"
echo "----------------------------------------------------------"
echo " Type each secret. They go to /etc/goat/.envrc.local"
echo " (mode 0600), never to removable media."
echo " Ctrl-C aborts; secrets are not persisted on abort."
echo "=========================================================="
echo ""

prompt_secret() {
  # prompt_secret <varname> <description>
  local var=$1 desc=$2 val confirm
  while true; do
    # IFS= keeps a space or tab at either end of the value.
    IFS= read -r -s -p "$desc: " val
    echo ""
    if [[ -z "$val" ]]; then
      echo "  (empty value not accepted; retry)" >&2
      continue
    fi
    IFS= read -r -s -p "$desc (confirm): " confirm
    echo ""
    if [[ "$val" == "$confirm" ]]; then
      printf -v "$var" '%s' "$val"
      break
    fi
    echo "  values do not match; retry" >&2
  done
}

# Per-profile secret set per CLAUDE.md / vars/site-required-env-vars.yml
prompt_secret PG_PASS "${SITE_UPPER}_PG_PASS (postgres superuser)"
prompt_secret REPLICATOR_PASS "${SITE_UPPER}_REPLICATOR_PASS (Spock replicator role)"

OTHER_ROLES=()
if [[ "$PROFILE" == "full" ]]; then
  prompt_secret NB_ENCKEY "${SITE_UPPER}_NB_ENCKEY (netbird DataStoreEncryptionKey, MUST match cluster)"
  prompt_secret BKP_KEY "${SITE_UPPER}_BKP_KEY (pgBackRest cipher pass)"
  prompt_secret RELAY_SECRET "${SITE_UPPER}_RELAY_SECRET (relay shared auth secret, MUST match cluster)"
  prompt_secret KRATOS_COOKIE "${SITE_UPPER}_KRATOS_COOKIE (Kratos cookie secret)"
  prompt_secret KRATOS_CIPHER "${SITE_UPPER}_KRATOS_CIPHER (Kratos cipher secret, MUST match cluster)"
  prompt_secret HYDRA_SYSTEM "${SITE_UPPER}_HYDRA_SYSTEM (Hydra system secret, MUST match cluster)"
  prompt_secret HYDRA_COOKIE "${SITE_UPPER}_HYDRA_COOKIE (Hydra cookie secret)"
  OWNER_EMAIL=""
  while [[ -z "$OWNER_EMAIL" ]]; do
    read -r -p "bootstrap_owner_email (the goatnet owner's email address): " OWNER_EMAIL
  done
  # The play's first check asks for the LUKS passphrase of both management hosts.
  for r in A B; do
    if [[ "$r" != "$ROLE" ]]; then OTHER_ROLES+=("$r"); fi
  done
fi

if [[ -n "$ROLE" ]]; then
  prompt_secret LUKS_PASS "${SITE_UPPER}_${ROLE}_LUKS_PASS (this host's LUKS unlock passphrase)"
else
  prompt_secret LUKS_PASS "${SITE_UPPER}_LUKS_PASS (this host's LUKS unlock passphrase)"
fi
for r in ${OTHER_ROLES[@]+"${OTHER_ROLES[@]}"}; do
  prompt_secret "LUKS_PASS_$r" "${SITE_UPPER}_${r}_LUKS_PASS (host $r's LUKS unlock passphrase)"
done

emit "first-boot.serial-prompt" "ok" '{"clock":"resumed"}'

# -- Phase 4: render .envrc.local ----------------------------------------
emit "first-boot.envrc-assemble" "start"
put() {
  # put <name> <value>: one export line. %q quotes the value for bash, so a quote,
  # a $ or a space in a typed secret reaches the play unchanged.
  printf 'export %s=%q\n' "$1" "$2"
}
{
  echo "# Block 68 first-boot generated $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "# Site:     $SITE_ID"
  echo "# Profile:  $PROFILE"
  echo "# Scenario: $SCENARIO"
  put "${SITE_UPPER}_PG_PASS" "$PG_PASS"
  put "${SITE_UPPER}_REPLICATOR_PASS" "$REPLICATOR_PASS"
  if [[ "$PROFILE" == "full" ]]; then
    put "${SITE_UPPER}_NB_ENCKEY" "$NB_ENCKEY"
    put "${SITE_UPPER}_BKP_KEY" "$BKP_KEY"
    put "${SITE_UPPER}_RELAY_SECRET" "$RELAY_SECRET"
    put "${SITE_UPPER}_KRATOS_COOKIE" "$KRATOS_COOKIE"
    put "${SITE_UPPER}_KRATOS_CIPHER" "$KRATOS_CIPHER"
    put "${SITE_UPPER}_HYDRA_SYSTEM" "$HYDRA_SYSTEM"
    put "${SITE_UPPER}_HYDRA_COOKIE" "$HYDRA_COOKIE"
    put GOAT_BOOTSTRAP_OWNER_EMAIL "$OWNER_EMAIL"
  fi
  if [[ -n "$ROLE" ]]; then
    put "${SITE_UPPER}_${ROLE}_LUKS_PASS" "$LUKS_PASS"
  else
    put "${SITE_UPPER}_LUKS_PASS" "$LUKS_PASS"
  fi
  for r in ${OTHER_ROLES[@]+"${OTHER_ROLES[@]}"}; do
    other="LUKS_PASS_$r"
    put "${SITE_UPPER}_${r}_LUKS_PASS" "${!other}"
  done
} > "$ENVRC"
chmod 0600 "$ENVRC"
chown root:root "$ENVRC"
emit "first-boot.envrc-assemble" "ok" "{\"path\":\"$ENVRC\"}"

# -- Phase 5: render group_vars overlay ----------------------------------
GVAR_DIR="$REPO_ROOT/ops/ansible/group_vars/${SITE_ID//-/_}_hosts"
mkdir -p "$GVAR_DIR"
{
  echo "---"
  echo "# Block 68 first-boot generated overlay $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "# Sources: USB userdata.yml + serial-console secrets"
  echo "site_id: $SITE_ID"
  echo "mgmt_stack_profile: $PROFILE"
  if [[ -n "$ROLE" ]]; then
    echo "router_role: $ROLE"
  fi
  echo "hardware_class: $HW_CLASS"
  echo "scenario_at_bringup: $SCENARIO"
  echo "wg_cp0_endpoint: $WG_ENDPOINT"
  echo "wg_cp0_relay_pubkey: $WG_PUBKEY"
  if [[ "$SCENARIO" == "spock-join" ]]; then
    echo "peer_site_mgmt_api: $PEER_API"
    echo "peer_site_pg_endpoint: $PEER_PG"
  fi
} > "$GVAR_DIR/local.yml"

# -- Phase 6: invoke site-bootstrap.yml against localhost ----------------
emit "first-boot.handoff" "start"
cd "$REPO_ROOT/ops/ansible"
# shellcheck disable=SC1090
source "$ENVRC"
# The play takes these secrets as variables. Each is handed over as a lookup of the
# environment, so the command line, which ps shows, holds the name and never the
# value. The plays read the other secrets from the environment.
# A last inventory makes this host, and only this host, a local connection. With
# -c local a task delegated to another host (a Spock peer) would run here instead.
THIS_HOST_INI="$(dirname "$ENVRC")/first-boot-this-host.ini"
printf '%s ansible_connection=local\n' localhost "$INVENTORY_NAME" > "$THIS_HOST_INI"
ANSIBLE_ARGS=(
  "${INVENTORY[@]}"
  -i "$THIS_HOST_INI"
  -e site_id="$SITE_ID"
  -e "postgres_superuser_password={{ lookup(\"env\", \"${SITE_UPPER}_PG_PASS\") }}"
)
if [[ "$PROFILE" == "full" ]]; then
  ANSIBLE_ARGS+=(
    -e "netbird_encryption_key={{ lookup(\"env\", \"${SITE_UPPER}_NB_ENCKEY\") }}"
    -e "pgbackrest_cipher_pass={{ lookup(\"env\", \"${SITE_UPPER}_BKP_KEY\") }}"
    -e 'bootstrap_owner_email={{ lookup("env", "GOAT_BOOTSTRAP_OWNER_EMAIL") }}'
  )
fi
# localhost runs the play that checks the environment; every other play targets the
# site's group, where this host goes by its inventory name.
ANSIBLE_ARGS+=(-l "localhost,$INVENTORY_NAME" site-bootstrap.yml)
if ansible-playbook "${ANSIBLE_ARGS[@]}"; then
  emit "first-boot.handoff" "ok"
else
  emit "first-boot.handoff" "fail" '{"hint":"site-bootstrap.yml exited non-zero; see ansible log"}'
  die "site-bootstrap.yml failed; see /var/log/ansible.log"
fi

# -- Phase 7: mark complete ----------------------------------------------
{
  echo "{"
  echo "  \"complete\": true,"
  echo "  \"site_id\": \"$SITE_ID\","
  echo "  \"profile\": \"$PROFILE\","
  echo "  \"scenario\": \"$SCENARIO\","
  echo "  \"completed_at\": \"$(date -u +%Y-%m-%dT%H:%M:%SZ)\""
  echo "}"
} > "$STATE_FILE"
chmod 0644 "$STATE_FILE"
emit "first-boot.done" "ok"
echo ""
echo "=========================================================="
echo " first-boot complete. Evidence: $JSONL"
echo "=========================================================="
