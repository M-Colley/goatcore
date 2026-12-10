#!/usr/bin/env bash
# A sever or restore directive acts on the subject's subscriptions in every
# Spock database, where the subject's node is named <subject> in netbird and
# <subject>_<db> in kratos and hydra (roles/ory-narrow-repset/tasks/per_db.yml).
# It matches exactly those two names, never a prefix: <subject>_a_kratos is
# another node (an intra-site pair's slot a) and is left alone.
#
# No containers: a stand-in `docker` on PATH answers the script's psql calls
# from a fixed Spock catalog and logs each subscription it was asked to change.
#
# Usage: ops/postgres/spock/tests/hub-authority/sever-node-names.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
SCRIPT="$REPO/ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh"

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"

# The catalog: <db> <origin node name> <subscription name>
cat > "$T/catalog" <<'EOF'
netbird site_b sub_site_b_to_site_c
netbird site_b_a sub_site_b_a_to_site_c
kratos site_b_kratos ory_sub_site_b_kratos_to_site_c_kratos
kratos site_b_a_kratos ory_sub_site_b_a_kratos_to_site_c_kratos
hydra site_b_hydra ory_sub_site_b_hydra_to_site_c_hydra
hydra site_b_a_hydra ory_sub_site_b_a_hydra_to_site_c_hydra
EOF

cat > "$T/bin/docker" <<'EOF'
#!/usr/bin/env bash
# Stand-in for `docker exec ... psql ... -d <db> -c <sql>`.
db="" sql=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -d) db="$2"; shift 2 ;;
    -c) sql="$2"; shift 2 ;;
    *) shift ;;
  esac
done
case "$sql" in
  *"current_setting('server_version_num')"*) echo '160004|16.4' ;;
  *"FROM goat_hub_directives_pending"*)
    [[ "$sql" == *"count(*)"* ]] && { echo 0; exit 0; }
    printf 'd-sever\tsever_site\tsite_b\t{}\thub\n'
    printf 'd-restore\trestore_site\tsite_b\t{}\thub\n' ;;
  *"INSERT INTO goat_hub_directive_applied"*)
    echo "$sql" | tr '\n' ' ' >> "$FAKE_LOG.verdicts"; echo >> "$FAKE_LOG.verdicts" ;;
  *"spock.sub_drop("*)
    # restore_site: one transaction drops and creates the subscription again.
    [[ "$sql" == *"spock.sub_create("* && "$sql" == *"synchronize_data := false"* && "$sql" == *"forward_origins := ARRAY[]::text[]"* ]] \
      || { echo "stand-in docker: a restore that does not create the subscription again unsynced, forwarding nothing: $sql" >&2; exit 3; }
    sub=$(grep -oE "'[^']*'" <<<"$sql" | head -1 | tr -d "'")
    echo "$db sub_recreate $sub" >> "$FAKE_LOG" ;;
  *"count(*) FROM spock.subscription"*) echo 0 ;;
  *"FROM spock.subscription"*)
    # Every quoted name in the statement is a node name it asks for.
    names=$(grep -oE "'[^']*'" <<<"$sql" | tr -d "'")
    while read -r cdb node sub; do
      [[ "$cdb" == "$db" ]] || continue
      grep -qxF "$node" <<<"$names" && echo "$sub"
    done < "$FAKE_CATALOG"
    exit 0 ;;
  *"spock.sub_disable("*|*"spock.sub_enable("*)
    verb=$(grep -oE 'sub_(disable|enable)' <<<"$sql")
    sub=$(grep -oE "'[^']*'" <<<"$sql" | head -1 | tr -d "'")
    echo "$db $verb $sub" >> "$FAKE_LOG"
    echo t ;;
  *) echo "stand-in docker: unexpected statement in $db: $sql" >&2; exit 3 ;;
esac
EOF
chmod +x "$T/bin/docker"

cat > "$T/env" <<'EOF'
HUB_DIRECTIVES_SITE=site_c
HUB_DIRECTIVES_HUB=hub
HUB_DIRECTIVES_DBS='netbird kratos hydra'
HUB_DIRECTIVES_KRATOS=''
HUB_DIRECTIVES_TEXTFILE=''
HUB_DIRECTIVES_POSTGRES=postgres-a
HUB_DIRECTIVES_OWNER_REASSERT=false
EOF

: > "$T/log"
out=$(PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_CATALOG="$T/catalog" \
      HUB_DIRECTIVES_ENV_FILE="$T/env" bash "$SCRIPT" 2>&1) || { echo "$out"; echo "FAIL: the script exited non-zero"; exit 1; }

want="netbird sub_disable sub_site_b_to_site_c
kratos sub_disable ory_sub_site_b_kratos_to_site_c_kratos
hydra sub_disable ory_sub_site_b_hydra_to_site_c_hydra
netbird sub_recreate sub_site_b_to_site_c
kratos sub_recreate ory_sub_site_b_kratos_to_site_c_kratos
hydra sub_recreate ory_sub_site_b_hydra_to_site_c_hydra"
got=$(cat "$T/log")
fail=0
if [[ "$got" != "$want" ]]; then
  echo "FAIL: subscriptions changed"
  echo "--- want"; echo "$want"; echo "--- got"; echo "$got"
  fail=1
fi
if ! grep -q "d-sever.*applied.*3 subscription(s) disabled" "$T/log.verdicts"; then
  echo "FAIL: the sever's recorded detail does not count three subscriptions"; cat "$T/log.verdicts"; fail=1
fi
if ! grep -q "d-restore.*applied.*3 subscription(s) re-created" "$T/log.verdicts"; then
  echo "FAIL: the restore's recorded detail does not count three re-created subscriptions"; cat "$T/log.verdicts"; fail=1
fi
[[ $fail == 0 ]] || exit 1
echo "ok: sever disables and restore re-creates the subject's netbird, kratos and hydra subscriptions, and no other node's"
