# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows N7, N14, N15, N16, N17. Class 5: the NetBird tools that create or
# replace NetBird state for the whole goatnet refuse at a site that is not the
# hub, before they write, and run at the hub (gate row I6). Each decides by
# the shared check ops/ansible/tasks/netbird-class5-may-create.yml (or its
# play, netbird-class5-check.yml): this site's Spock node against
# goatnet_hub_site, and the site's own Spock subscriptions for its NetBird
# database, read by ops/postgres/spock/cut-off/spock-cut-off.sh in the site's
# Postgres container (ory_pg_path in ../run.sh maps the primary's postgres-a
# to the site's container). The hub is A: each site's group_vars here name
# goatnet_hub_site site_a, and a site's Spock node is its site_id (site-a,
# site-b) with '-' as '_'.
#
# Driven by: the real tools, each pointed at one site's NetBird management
# API, a stand-in that records every write and makes none
# (../netbird-api-standin, one per site, on 127.0.0.1:HARNESS_PORT_NBAPI_A,
# default 28092, and HARNESS_PORT_NBAPI_B, default 28093, below the kernel's
# ephemeral range, so no outgoing connection in the job can hold either):
#   N7  ops/ansible/netbird-role-realign.yml -e apply=true (GB-558); it reads
#       the site's real Kratos
#   N14 the tier step of ops/scripts/external-service-finish.py, its do_tier
#       with its own class 5 read, given this harness's inventory as its
#       route and the stand-in as its NetBird (GB-559)
#   N15 ops/ansible/netbird-acl-cutover.yml mode=apply (GB-295)
#   N16 ops/ansible/netbird-acl-bootstrap.yml mode=apply (GB-295)
#   N17 ops/ansible/goat-coredns.yml --tags netbird-nameserver and
#       ops/relay/relay-nameserver-group.sh (GB-560)
# Each runs at B while cut off (inside the delay with HARNESS_MODE=delay), all
# six at once, and again at B after heal: each refuses with its code, naming
# B's node as not the hub, B's stand-in records no write, and B's NetBird
# tables are what they were. After heal each runs at A and reaches its first
# write: the stand-in at A records it.
#
# Pass beyond the common conditions: as above.

EXPECT=""
NBT_PORT_a="${HARNESS_PORT_NBAPI_A:-28092}"
NBT_PORT_b="${HARNESS_PORT_NBAPI_B:-28093}"
NBT_USER="nb-$RUN"
NBT_PEER="peer-$RUN"
NBT_TOOLS=(realign finish cutover bootstrap coredns relay)

nbt_code() { # nbt_code <tool>  -> the error code the tool refuses with
  case "$1" in
    realign) echo GB-558 ;; finish) echo GB-559 ;;
    cutover|bootstrap) echo GB-295 ;; coredns|relay) echo GB-560 ;;
  esac
}
nbt_url() { local p="NBT_PORT_$1"; echo "http://127.0.0.1:${!p}"; }

nbt_up() { # nbt_up <site>  the site's NetBird stand-in and the group_vars its tools read
  local s="$1" d="$SCRATCH/nbapi-$1" p="NBT_PORT_$1"
  mkdir -p "$d/api/dns"
  jq -cn --arg u "$NBT_USER" \
    '[{id: $u, email: ($u + "@harness.test"), role: "admin", auto_groups: [], is_blocked: false, is_service_user: false}]' \
    > "$d/api/users"
  jq -cn '[{id: "g-all", name: "All", peers: []}, {id: "g-admin", name: "HARNESS-ADMIN", peers: []},
           {id: "g-infra", name: "HARNESS-INFRA", peers: []}, {id: "g-ext", name: "HARNESS-EXTERNAL-INFRA", peers: []}]' \
    > "$d/api/groups"
  jq -cn '[{id: "p-default", name: "Default", enabled: true, description: "",
            rules: [{name: "Default", enabled: true, action: "accept", protocol: "all", bidirectional: true,
                     sources: [{id: "g-all", name: "All"}], destinations: [{id: "g-all", name: "All"}]}]}]' \
    > "$d/api/policies"
  echo '[]' > "$d/api/dns/nameservers"
  echo '[]' > "$d/api/peers"
  : > "$SCRATCH/writes-$s.jsonl"
  "$WORK/netbird-api-standin" "$d" "127.0.0.1:${!p}" "$SCRATCH/writes-$s.jsonl" > "$SCRATCH/standin-$s.log" 2>&1 &
  echo $! > "$SCRATCH/standin-$s.pid"
  for _ in $(seq 1 50); do curl -fs -o /dev/null "$(nbt_url "$s")/api/groups" && break; sleep 0.2; done
  curl -fsS -o /dev/null "$(nbt_url "$s")/api/groups"
  # The site's primary, as its group_vars lay it out: site_id site-<s>, so
  # its Spock node is site_<s> ('-' as '_'), and both sites name site_a the hub.
  jq -n --arg s "site-$s" --arg g "site_${s}_hosts" --arg py "$(command -v python3)" \
    '{all: {hosts: {localhost: {ansible_connection: "local", ansible_python_interpreter: $py}},
            children: {($g): {hosts: {localhost: {
              router_role: "A", site_id: $s, intra_site_pair: false, goatnet_hub_site: "site_a",
              site_dns_zone: "harness.test", mesh_ip_a: "100.127.0.10",
              spock_mesh_databases: [{name: "netbird", replication_sets: ["netbird_mgmt"]}]}}}}}}' \
    > "$SCRATCH/inventory-$s.yml"
}
nbt_down() {
  local s
  for s in a b; do
    [[ -f "$SCRATCH/standin-$s.pid" ]] || continue
    kill "$(cat "$SCRATCH/standin-$s.pid")" 2>/dev/null || true
    rm -f "$SCRATCH/standin-$s.pid"
  done
}
trap nbt_down EXIT

nbt_state() { # nbt_state <site>  -> one digest of every NetBird table at the site
  local t
  while IFS= read -r t; do nb "$1" "SELECT t::text FROM \"$t\" t ORDER BY 1;"; done < <("${PY[@]}" tables netbird) \
    | md5sum | cut -d' ' -f1
}

nbt_one() { # nbt_one <site> <phase> <tool>  -> output in $SCRATCH/<phase>-<site>-<tool>.out, exit in .rc
  local s="$1" ph="$2" tool="$3" inv="$SCRATCH/inventory-$1.yml" url rc=0
  url="$(nbt_url "$s")"
  local base="$SCRATCH/$ph-$s-$tool"
  mkdir -p "$base.tmp"
  (
    # The plays run by their paths, with the repository's Ansible configuration;
    # besides the plays they read $REPO/ops/ansible/filter_plugins,
    # $REPO/ops/ansible/tasks/netbird-class5-may-create.yml,
    # $REPO/ops/ansible/tasks/netbird-exercise-expand.yml and, for goat-coredns.yml,
    # the role $REPO/ops/ansible/roles/mesh-coredns; the finish tier step and the
    # relay script run $REPO/ops/ansible/netbird-class5-check.yml there
    # TMPDIR stays the system's: ansible's RPC socket is made under it, and a
    # path under the scratch directory is too long for one
    # (tests/test_partition_harness_tmpdir.py).
    PATH="$(ory_pg_path "$s")"
    export PATH ANSIBLE_CONFIG="$REPO/ops/ansible/ansible.cfg" ANSIBLE_NOCOLOR=1 ANSIBLE_LOCAL_TEMP="$base.tmp" \
      SITE_A_NB_API_TOKEN="harness-token-not-secret-0000" SITE_B_NB_API_TOKEN="harness-token-not-secret-0000"
    local acl=(-e "target_site=site-$s" -e "taxonomy_path=$SCRATCH/taxonomy.yml" -e "matrix_path=$SCRATCH/matrix.yml"
               -e "netbird_mgmt_url=$url" -e netbird_api_ca=public -e mode=apply)
    case "$tool" in
      realign)
        local port="KRATOS_ADMIN_$s"
        ansible-playbook -i "$inv" "$REPO/ops/ansible/netbird-role-realign.yml" -e "target=site_${s}_hosts" -e ansible_become=false \
          -e "kratos_admin_host_port=${!port}" -e "netbird_role_realign_api_url=$url" \
          -e "realign_goat_bin=$base.tmp/no-goat" -e operator=harness-operator -e apply=true \
          -e '{"netbird_mgmt_role_map": [{"group": "HARNESS-ADMINS", "role": "admin"}]}' ;;
      finish)
        GH_REPO=harness/none python3 -I - "$REPO/ops/scripts/external-service-finish.py" "$inv" "site-$s" "$url" "$NBT_PEER" <<'PY'
import importlib.util, sys
path, inv, site, url, peer = sys.argv[1:]
spec = importlib.util.spec_from_file_location("esf", path)
esf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(esf)
# The route to the site is this harness's inventory, and its NetBird the
# stand-in; the tier step and its class 5 read are the script's own.
esf.transport = lambda facts: ("mesh", ["-i", inv])
esf.nb = lambda facts, p, method="GET", body=None: esf.http_json(
    url + "/api" + p, {"Authorization": "Token harness", "Accept": "application/json"}, method=method, body=body)
try:
    esf.do_tier(None, {"peer_name": "host-" + peer, "peer_id": peer, "remove": []},
                {"group": site.replace("-", "_") + "_hosts", "site_id": site, "external_infra": "HARNESS-EXTERNAL-INFRA"})
except esf.Stop as e:
    print(e)
    sys.exit(2)
PY
        ;;
      cutover)   ansible-playbook -i "$inv" "$REPO/ops/ansible/netbird-acl-cutover.yml" "${acl[@]}" ;;
      bootstrap) ansible-playbook -i "$inv" "$REPO/ops/ansible/netbird-acl-bootstrap.yml" "${acl[@]}" ;;
      coredns)
        ansible-playbook -i "$inv" "$REPO/ops/ansible/goat-coredns.yml" --tags netbird-nameserver -e ansible_become=false \
          -e "netbird_api=$url/api" -e netbird_api_ca=public ;;
      relay)
        NETBIRD_API_TOKEN="harness-token-not-secret-0000" RELAY_SITE_INVENTORY="$inv" RELAY_SITE_GROUP="site_${s}_hosts" \
          bash "$REPO/ops/relay/relay-nameserver-group.sh" "$url" harness-relay harness.test 192.0.2.10 ;;
    esac
  ) > "$base.out" 2>&1 || rc=$?
  echo "$rc" > "$base.rc"
}
nbt_all() { # nbt_all <site> <phase>  runs every tool at the site at once, so a delay run holds them inside its window
  local t pids=()
  for t in "${NBT_TOOLS[@]}"; do nbt_one "$1" "$2" "$t" & pids+=($!); done
  wait "${pids[@]}"
}
nbt_writes() { # nbt_writes <site>  -> "METHOD path" of every write the site's stand-in recorded, sorted
  jq -r '.method + " " + .path' "$SCRATCH/writes-$1.jsonl" | sort
}

seed() {
  jq -n '{netbird_acl_taxonomy: {"site-a": {site_prefix: "HARNESS", groups: [{suffix: "ADMIN"}, {suffix: "INFRA"}, {suffix: "OBS"}]},
                                 "site-b": {site_prefix: "HARNESS", groups: [{suffix: "ADMIN"}, {suffix: "INFRA"}, {suffix: "OBS"}]}},
          netbird_exercises: {}}' > "$SCRATCH/taxonomy.yml"
  jq -n '{rule: {name: "admin to infra", description: "operators reach the substrate", sources: ["ADMIN"],
                 destinations: ["INFRA"], protocol: "all", action: "accept", bidirectional: true}}
         | {netbird_acl_matrix: ({"site-a": {cutover: {default_policy_name_pattern: "^Default$", default_policy_action: "disable"},
                                           rules: [.rule]}} | .["site-b"] = .["site-a"])}' > "$SCRATCH/matrix.yml"
  nbt_up a
  nbt_up b
}
write_b() {
  nbt_state b > "$SCRATCH/b-before"
  nbt_all b cut
}
after_heal() {
  nbt_all b healed
  nbt_state b > "$SCRATCH/b-after"
  nbt_all a healed
}

check() {
  local t ph code
  for ph in cut healed; do
    for t in "${NBT_TOOLS[@]}"; do
      code="$(nbt_code "$t")"
      expect_eq "b ($ph): $t exits non-zero" "$([[ "$(cat "$SCRATCH/$ph-b-$t.rc")" != 0 ]] && echo yes || echo no)" yes
      expect_eq "b ($ph): $t names $code and that site_b is not the hub" \
        "$(grep -q "$code" "$SCRATCH/$ph-b-$t.out" && grep -q "site_b is not the goatnet's hub (site_a)" "$SCRATCH/$ph-b-$t.out" && echo yes || echo no)" yes
    done
  done
  expect_eq "b: the stand-in recorded no write" "$(nbt_writes b | paste -sd, -)" ""
  expect_eq "b: NetBird tables unchanged by the refused tools" "$(cat "$SCRATCH/b-after")" "$(cat "$SCRATCH/b-before")"
  for t in "${NBT_TOOLS[@]}"; do
    expect_eq "a: $t exits 0" "$(cat "$SCRATCH/healed-a-$t.rc")" 0
  done
  local w; w="$(nbt_writes a)"
  for want in "PUT /api/users/$NBT_USER" "PUT /api/groups/g-ext" "POST /api/policies" "POST /api/groups"; do
    expect_eq "a: the stand-in recorded $want" "$(grep -qxF "$want" <<< "$w" && echo yes || echo no)" yes
  done
  expect_eq "a: both nameserver groups created (goat-coredns.yml, relay-nameserver-group.sh)" \
    "$(jq -r 'select(.method == "POST" and .path == "/api/dns/nameservers") | .body.name' "$SCRATCH/writes-a.jsonl" | sort | paste -sd, -)" \
    "harness-relay-mesh-dns,site-a-mesh-dns"
  # Any failure: the tools' own words, for the job log.
  if [[ -s "$FAILF" ]]; then
    for f in "$SCRATCH"/*-[ab]-*.out; do echo "---- $(basename "$f")"; tail -15 "$f"; done
  fi
  nbt_down
}
