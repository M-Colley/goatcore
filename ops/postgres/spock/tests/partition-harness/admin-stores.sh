# shellcheck shell=bash disable=SC2034  # sourced by run.sh; DBS and EXTRA are its arrays
# The admin stores in the partition harness: the portal registry and the id
# console (design island-mode-multi-writer.md §2.1 and §6; gate row I2).
#
# No role puts these databases in a replication set yet (program step 6). The
# harness does, with the tables each store declares in Go (harness.py,
# STORE_TABLES), so a scenario shows what a write does when one does:
#   - portal_registry, at the schema the portal runs on: the registry's
#     MigrateAndOpen applies every migration (portal-schema/main.go), repset
#     portal_registry;
#   - id_console_onboard and id_console_orgs, made by the console's own
#     migrations when it starts, repset id_console. The console runs at each
#     site, built from ops/goat-id-console;
#   - an onboard-runner per site, built from ops/onboard-runner, run one cycle at
#     a time against its site's console. Its mint is mint-standin.sh, and the
#     harness makes the mint's writes at that site (admin_stores_apply_mints).
#
# Sourced by run.sh after DBS and EXTRA are declared and two-site.sh is loaded.
# Inputs, each optional: CONSOLE_IMAGE (built here when unset), RUNNER_BIN
# (built here when unset), HARNESS_PORT_CONSOLE_A (28080), HARNESS_PORT_CONSOLE_B
# (28081). Images built here are tagged with the run's prefix.

DBS+=(portal_registry id_console_onboard id_console_orgs)
EXTRA+=("$PFX-console-a" "$PFX-console-b" "$PFX-operator-proxy" "$PFX-netbird-api")
CONSOLE_PORT_a="${HARNESS_PORT_CONSOLE_A:-28080}"
CONSOLE_PORT_b="${HARNESS_PORT_CONSOLE_B:-28081}"
CONSOLE_TOKEN="partition-harness-runner-token-not-secret"
# A second operator principal, for the operator-key two-person rule: a request
# filed with the runner's key is decided with this one (requester != decider).
CONSOLE_DECIDER_TOKEN="partition-harness-decider-token-not-secret"
CONSOLE_ENV="zagros"
# Each site's console and runner know their site's Spock node name (site_a,
# site_b: ../lib/two-site.sh) and the hub, site A (design §9.1 P5), so the
# console's onboarding store is at schema version 2 with owner_site.
CONSOLE_HUB="site_a"
# Every write class is open at both sites (design §9.2): the scenarios make
# each class's writes at the site that is not the hub and measure what
# replication does with them. Without this, the console at site B refuses
# every write.
CONSOLE_WRITE_CLASSES="1,2,3,4,5"
# Each console's stale-claim sweep runs this often (ONBOARD_CLAIM_SWEEP_EVERY),
# so a scenario that waits for it fits inside the delay run's window.
CONSOLE_CLAIM_SWEEP_SECONDS=2
# The group a dormancy hold puts a peer in, and the one it took the peer out of
# (hold_record); the stand-in's group list holds both.
NB_HOLD_GROUP="ZAGROS-PROBATION-member"
NB_PRIOR_GROUP="zagros-members"
STORES_BUILT="$WORK/admin-stores.built"

admin_stores_build() { # in the background while the sites come up; writes $STORES_BUILT on success
  exec > "$WORK/admin-stores-build.log" 2>&1
  local portal="$REPO/ops/goat-zenoh-portal" go_image c
  # The portal's own build image, read from its Dockerfile.
  go_image="$(awk '$1 == "FROM" && $3 == "AS" && $4 == "build" { print $2; exit }' "$portal/Dockerfile")"
  [[ -n "$go_image" ]] || { echo "::error::no build stage image in $portal/Dockerfile"; return 1; }
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e CGO_ENABLED=0 -e GOWORK=off \
    -v "$portal:/src:ro" -v "$HERE/portal-schema/main.go:/helper.go:ro" -v "$WORK:/out" "$go_image" \
    sh -ec 'cp -r /src /tmp/m && mkdir -p /tmp/m/cmd/harness-schema &&
            grep -v "^//go:build ignore" /helper.go > /tmp/m/cmd/harness-schema/main.go &&
            cd /tmp/m && go build -o /out/harness-schema ./cmd/harness-schema &&
            go build -o /out/pubsub-export ./cmd/pubsub-export &&
            go build -o /out/goat-zenoh-portal ./cmd/portal' >/dev/null
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e CGO_ENABLED=0 -e GOWORK=off \
    -v "$HERE/netbird-api-standin/main.go:/standin.go:ro" -v "$WORK:/out" "$go_image" \
    sh -ec 'mkdir -p /tmp/s && grep -v "^//go:build ignore" /standin.go > /tmp/s/main.go &&
            cd /tmp/s && go build -o /out/netbird-api-standin main.go' >/dev/null
  # The console's own store code, for writes whose route is not built
  # (console-store/main.go), with the console module's build image.
  go_image="$(awk '$1 == "FROM" && $3 == "AS" && $4 == "build" { print $2; exit }' "$REPO/ops/goat-id-console/Dockerfile")"
  [[ -n "$go_image" ]] || { echo "::error::no build stage image in $REPO/ops/goat-id-console/Dockerfile"; return 1; }
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e CGO_ENABLED=0 -e GOWORK=off \
    -v "$REPO/ops/goat-id-console:/src:ro" -v "$HERE/console-store/main.go:/helper.go:ro" -v "$WORK:/out" "$go_image" \
    sh -ec 'cp -r /src /tmp/m && mkdir -p /tmp/m/cmd/harness-console &&
            grep -v "^//go:build ignore" /helper.go > /tmp/m/cmd/harness-console/main.go &&
            cd /tmp/m && go build -o /out/harness-console ./cmd/harness-console' >/dev/null
  if [[ -z "${CONSOLE_IMAGE:-}" ]]; then
    CONSOLE_IMAGE="goat-id-console:partition-harness-$PFX"
    docker build -q -t "$CONSOLE_IMAGE" "$REPO/ops/goat-id-console" >/dev/null
  fi
  if [[ -z "${RUNNER_BIN:-}" ]]; then
    RUNNER_BIN="$WORK/onboard-runner"
    docker build -q --target build -t "onboard-runner-build:partition-harness-$PFX" "$REPO/ops/onboard-runner" >/dev/null
    c="$(docker create "onboard-runner-build:partition-harness-$PFX")"
    docker cp -q "$c:/onboard-runner" "$RUNNER_BIN"
    docker rm "$c" >/dev/null
  fi
  printf 'CONSOLE_IMAGE=%q\nRUNNER_BIN=%q\n' "$CONSOLE_IMAGE" "$RUNNER_BIN" > "$STORES_BUILT"
}

admin_stores_schema() { # each site: the portal's schema, then its console on its own two databases
  local s db port
  if [[ ! -f "$STORES_BUILT" ]]; then
    echo "::error::the portal schema helper, console image or onboard-runner did not build"
    tail -20 "$WORK/admin-stores-build.log" 2>/dev/null || true
    exit 1
  fi
  # shellcheck disable=SC1090
  source "$STORES_BUILT"
  for s in a b; do
    for db in portal_registry id_console_onboard id_console_orgs; do q "$s" "$db" "CREATE EXTENSION IF NOT EXISTS spock;"; done
    docker run --rm --network "$NET" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
      --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
      "host=$PFX-$s user=postgres password=$PW dbname=portal_registry sslmode=disable"
  done
  echo "  portal registry at the portal's schema at both sites: $("${PY[@]}" tables portal_registry | wc -l | tr -d ' ') declared tables"
  # The operator pages are reached the way a deployment reaches them: through
  # one trusted proxy, which sets the X-Forwarded-* identity. Here that proxy is
  # a curl container on the harness network (op, below), named in each
  # console's TRUSTED_PROXY_HOSTS. The console trusts that identity from no
  # other peer (checked below).
  docker run -d --name "$PFX-operator-proxy" --network "$NET" --entrypoint sleep "$IMAGE" infinity >/dev/null
  # The live mesh state the console reads for a hold release and for the
  # reactivation queue (C17, C22): a stand-in for NetBird management's
  # GET /api/peers and /api/groups, serving files the scenarios write (live_peer),
  # and the hold-record file the lifecycle sweep keeps (hold_record), one for both
  # sites. Every console's enrollment watcher reads the same API; its interval
  # is longer than a run, so it reads once, at start, before any proposal.
  mkdir -p "$WORK/netbird-api/api" "$WORK/hold-records"
  echo '[]' > "$WORK/netbird-api/api/peers"
  # The console checks /api/users for recovery subjects without a NetBird account.
  echo '[]' > "$WORK/netbird-api/api/users"
  echo "[{\"id\": \"g-all\", \"name\": \"All\"}, {\"id\": \"g-hold\", \"name\": \"$NB_HOLD_GROUP\"}, {\"id\": \"g-prior\", \"name\": \"$NB_PRIOR_GROUP\"}]" \
    > "$WORK/netbird-api/api/groups"
  : > "$WORK/hold-records/hold-records.jsonl"
  docker run -d --name "$PFX-netbird-api" --network "$NET" --user "$(id -u):$(id -g)" \
    -v "$WORK/netbird-api:/srv:ro" -v "$WORK/netbird-api-standin:/usr/local/bin/netbird-api-standin:ro" \
    --entrypoint /usr/local/bin/netbird-api-standin "$IMAGE" /srv :8080 >/dev/null
  for s in a b; do
    port="CONSOLE_PORT_$s"
    # Each site's operator-key directory (OPERATOR_KEY_DIR, read by that site's
    # portal in a deployment) is a scratch directory here; the console runs as
    # the harness user so the scenarios can read it and the run can remove it.
    mkdir -p "$WORK/operator-keys-$s"
    ts_run_published "${!port}" docker run -d --name "$PFX-console-$s" --network "$NET" -p "127.0.0.1:${!port}:8080" \
      --user "$(id -u):$(id -g)" \
      -e ONBOARD_DB_DSN="host=$PFX-$s user=postgres password=$PW dbname=id_console_onboard sslmode=disable" \
      -e ORG_DB_DSN="host=$PFX-$s user=postgres password=$PW dbname=id_console_orgs sslmode=disable" \
      -e ONBOARD_OPERATOR_API_KEYS="onboard-runner:$CONSOLE_TOKEN,harness-decider:$CONSOLE_DECIDER_TOKEN" \
      -e OPERATOR_KEY_DIR=/operator-keys -v "$WORK/operator-keys-$s:/operator-keys" \
      -e GOAT_SITE="site_$s" -e GOAT_HUB_SITE="$CONSOLE_HUB" -e GOAT_ISLAND_WRITE_CLASSES="$CONSOLE_WRITE_CLASSES" \
      -e IDP_TENANT_KRATOS_ADMIN_URL="http://$PFX-kratos-$s:4434" \
      -e STEP_UP_ENFORCED=false -e ONBOARD_CLAIM_SWEEP_EVERY="${CONSOLE_CLAIM_SWEEP_SECONDS}s" \
      -e NOTIFY_GOATNET="$CONSOLE_ENV" -e NOTIFY_MGMT_URL="http://$PFX-netbird-api:8080" \
      -e ENROLL_WATCH_NB_TOKEN=partition-harness-netbird-token-not-secret -e ENROLL_WATCH_INTERVAL=24h \
      -e GOATNET_REBUILD_APPROVERS= \
      -e MEMBERSHIP_AUTHORITY=ungoverned \
      -e HOLD_RECORDS_PATH=/hold-records/hold-records.jsonl -v "$WORK/hold-records:/hold-records:ro" \
      -e TRUSTED_PROXY_HOSTS="$PFX-operator-proxy" \
      -e PERMISSIONS_YAML_PATH=/etc/goat-id-console/group-permissions.yml \
      -v "$REPO/ops/permissions/group-permissions.yml:/etc/goat-id-console/group-permissions.yml:ro" \
      "$CONSOLE_IMAGE" >/dev/null
  done
  for s in a b; do
    port="CONSOLE_PORT_$s"
    for _ in $(seq 1 60); do curl -fs -o /dev/null "http://127.0.0.1:${!port}/healthz" && break; sleep 1; done
    curl -fsS -o /dev/null "http://127.0.0.1:${!port}/healthz" \
      || { echo "::error::the console at site $s did not come up"; docker logs "$PFX-console-$s" 2>&1 | tail -20; exit 1; }
  done
  echo "  console at both sites, its two stores migrated by the console"
}

admin_stores_seed() { # at A, before the baseline: the operator the proxy signs in, an IAM-ADMIN identity
  # The console checks the signed-in operator against its own Kratos on each
  # request (liveActor): the identity must exist there, active, with a group
  # that grants admin on id-admin-console (ops/permissions/group-permissions.yml).
  kratos_create a operator@example.org "Harness operator" '{"groups": ["IAM-ADMIN"]}' > "$WORK/operator.id"
  [[ "$(cat "$WORK/operator.id")" =~ ^[0-9a-f-]{36}$ ]] || { echo "::error::the operator identity was not created at A"; exit 1; }
  # The second operator principal (harness-decider) is a per-person key: the
  # console accepts it only while an onboarding record names its holder and
  # that login is live with an admin group (operatorOwnerGate). Its record is
  # this operator's, filed under its own env so no runner cycle (--only-env)
  # mints it.
  con_admit a harness-decider operator@example.org "$CONSOLE_ENV-roster" > "$WORK/decider.proposal" \
    || { echo "::error::the second operator's onboarding record was not filed at A"; exit 1; }
}

admin_stores_check_proxy() { # the operator identity is taken from the trusted proxy only
  local s got
  for s in a b; do
    got="$(op_code "$s" docker exec "$PFX-operator-proxy")"
    [[ "$got" == 200 ]] || { echo "::error::site $s: the operator page answered $got through the trusted proxy"; exit 1; }
    got="$(op_code "$s" docker run --rm --network "$NET" --entrypoint /usr/bin/env "$IMAGE")"
    [[ "$got" != 200 ]] || { echo "::error::site $s: the console took X-Forwarded-Email from a peer that is not its proxy"; exit 1; }
  done
  echo "  operator pages: the identity is taken from the trusted proxy, and refused from another peer"
}
op_code() { # op_code <site> <command that runs curl ...>  -> the HTTP status of GET /onboarding with the operator's headers
  local s="$1"; shift
  # shellcheck disable=SC2046  # op_headers is a list of words
  "$@" curl -s -o /dev/null -w '%{http_code}' $(op_headers) "http://$PFX-console-$s:8080/onboarding" || true
}

admin_stores_wire() {
  wire portal_registry    "$("${PY[@]}" repset portal_registry)"
  wire id_console_onboard "$("${PY[@]}" repset id_console_onboard)"
  wire id_console_orgs    "$("${PY[@]}" repset id_console_orgs)"
}

# ---------------------------------------------------------------- helpers for scenarios
op_headers() { # the operator's identity as the proxy sets it (admin_stores_seed); words without spaces
  echo "-H X-Forwarded-Email:operator@example.org -H X-Forwarded-User:$(cat "$WORK/operator.id") -H X-Forwarded-Groups:IAM-ADMIN"
}
op() { # op <site> <METHOD> <path> [curl args ...]   an operator page, through the trusted proxy; prints the body
  local s="$1" m="$2" p="$3"; shift 3
  # shellcheck disable=SC2046  # op_headers is a list of words
  docker exec "$PFX-operator-proxy" curl -sS -X "$m" $(op_headers) "$@" "http://$PFX-console-$s:8080$p"
}
op_csrf() { # op_csrf <site>  -> the console's form token, read from the invite page's form
  op "$1" GET /onboarding/invite | sed -n 's/.*name="csrf" value="\([^"]*\)".*/\1/p' | head -1
}
hold_record() { # hold_record <peer id> <hold began, unix s>   a dormancy hold record, as the lifecycle sweep writes one
  jq -cn --arg peer "$1" --argjson at "$2" --arg site "$CONSOLE_ENV" \
    --arg hold "$NB_HOLD_GROUP" --arg prior "$NB_PRIOR_GROUP" \
    '{v: 1, lane: "dormancy", site: $site, peer_id: $peer, peer_name: ("host-" + $peer), handle: "harness",
      entered_at: ($at | todate), hold_group: $hold, prior_groups: [$prior], actor: "lifecycle-sweep"}' \
    >> "$WORK/hold-records/hold-records.jsonl"
}
live_peer() { # live_peer <peer id> <group> ...   the peer as NetBird management lists it, in these groups
  local f="$WORK/netbird-api/api/peers" groups
  groups="$(printf '%s\n' "$@" | tail -n +2 | jq -R '{id: ("g-" + .), name: .}' | jq -cs .)"
  jq -c --arg peer "$1" --argjson groups "$groups" \
    '[.[] | select(.id != $peer)] + [{id: $peer, name: ("host-" + $peer), connected: true, ip: "100.127.0.10", groups: $groups}]' \
    "$f" > "$f.new" && mv "$f.new" "$f"
}
reg() { q "$1" portal_registry "$2"; }
cdb() { q "$1" id_console_onboard "$2"; }
con_store() { # con_store <site> <command> [arg ...]   the console's own store code at that site (console-store/main.go)
  local s="$1" c="$2"; shift 2
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/harness-console:/usr/local/bin/harness-console:ro" \
    --entrypoint /usr/local/bin/harness-console "$IMAGE" \
    "$c" "host=$PFX-$s user=postgres password=$PW dbname=id_console_onboard sslmode=disable" "site_$s" "$CONSOLE_HUB" "$@"
}
now_s() { date +%s; }

reg_org() { # reg_org <site> <prefix>   an approved org, as CreateVendor then ApproveVendor leave it
  # The org row holds no API key from schema version 5 (vendor_api_keys does).
  reg "$1" "INSERT INTO vendors (prefix, display_name, approved_at, approver, created_at)
            VALUES ('$2', '$2', $(now_s), 'partition-harness', $(now_s));"
}
reg_topic() { # reg_topic <site> <org> <key pattern> [format]  -> the new topic's id, or "refused: <reason>"
  # CreateTopic: the id is derived from the org and key pattern (schema
  # version 5, class 1); a unique violation is what the portal reports as
  # "topic exists".
  local out
  if out="$(reg "$1" "INSERT INTO topics (vendor_prefix, key_pattern, format, created_at)
                      VALUES ('$2', '$3', '${4:-json}', $(now_s)) RETURNING id;" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(grep -E 'ERROR|DETAIL' <<<"$out" | sed -E 's/^.*(ERROR|DETAIL): *//' | paste -sd ' ' -)"
  fi
}

reg_owned() { # reg_owned <site> <table>  -> the design's owner filter for a class 2 write at that site
  # Design §3.1 class 2: a write to an owned row carries AND owner_site = <this
  # site>, so a site that does not own the row changes nothing. A table without
  # owner_site (the portal registry today) gets no filter: the write is made as
  # the portal makes it now, and a scenario that expects the refusal fails.
  if [[ "$(reg "$1" "SELECT count(*) FROM information_schema.columns WHERE table_name = '$2' AND column_name = 'owner_site';")" == 1 ]]; then
    echo " AND $2.owner_site = 'site_$1'"
  fi
}
reg_rows() { # reg_rows <site> <write ... RETURNING 1>  -> the number of rows the write changed
  reg "$1" "WITH w AS ($2) SELECT count(*) FROM w;"
}

reg_ledger() { # reg_ledger <site> <kind> <subject>  -> ledger rows for that subject (design §3.1 class 3)
  # The design gives portal_registry the ADR 1193 ledger, goat_revocations; a
  # registry without one has no ledger, and the answer says so.
  if [[ "$(reg "$1" "SELECT to_regclass('goat_revocations') IS NOT NULL;")" != t ]]; then
    echo "no ledger: portal_registry has no goat_revocations"; return 0
  fi
  reg "$1" "SELECT count(*) FROM goat_revocations WHERE kind = '$2' AND subject_id = '$3';"
}

reg_pool() { # reg_pool <n>   at A: a slot pool of n free slots (idx 0..n-1), as InitializeSlotPool bakes it
  # With the design's slot_ranges table (§3.1 class 2), the lower half of the
  # pool is A's range and the upper half B's, as the hub cuts it at bake time.
  local i sql=""
  for ((i = 0; i < $1; i++)); do
    sql+="INSERT INTO slots (slot_id, idx) VALUES ('$(xid)$(xid | cut -c1-12)', $i);"
  done
  if [[ "$(reg a "SELECT to_regclass('slot_ranges') IS NOT NULL;")" == t ]]; then
    sql+="INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_a', 0, $(($1 / 2 - 1))), ('site_b', $(($1 / 2)), $(($1 - 1)));"
  fi
  reg a "$sql"
}
reg_ranged() { # reg_ranged <site>  -> the design's range filter for a slot claim at that site
  # Without slot_ranges (the portal today) there is no filter: the claim takes
  # the lowest free slot fleet-wide, as AllocateSlot does.
  if [[ "$(reg "$1" "SELECT to_regclass('slot_ranges') IS NOT NULL;")" == t ]]; then
    echo " AND EXISTS (SELECT 1 FROM slot_ranges r WHERE r.site = 'site_$1' AND slots.idx BETWEEN r.lo AND r.hi)"
  fi
}
reg_claim() { # reg_claim <site> <system handle>  -> the claimed slot's anchor, or "refused: <reason>"
  # allocateSlot (ops/goat-zenoh-portal/internal/registry/slots.go): refuse an
  # alias that already holds a live slot, then assign the lowest free slot and
  # advance its generation, in one transaction.
  local dup out
  dup="$(reg "$1" "SELECT count(*) FROM slots WHERE assigned_to = '$2' AND revoked_at IS NULL;")"
  if [[ "$dup" != 0 ]]; then echo "refused: alias taken"; return 0; fi
  out="$(reg "$1" "UPDATE slots SET assigned_to = '$2', assigned_at = $(now_s), revoked_at = NULL, identity_id = NULL,
                     enrolled_by = NULL, cert_minted_at = NULL, collected_at = NULL, generation = generation + 1
                   WHERE slot_id = (SELECT slot_id FROM slots WHERE assigned_to IS NULL$(reg_ranged "$1")
                                    ORDER BY idx LIMIT 1 FOR UPDATE SKIP LOCKED)
                   RETURNING slot_id;")"
  echo "${out:-refused: slot pool exhausted}"
}

reg_go() { # reg_go <site> <subcommand> [arg ...]   the portal's own code at that site (portal-schema/main.go)
  local site="$1" sub="$2"; shift 2
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
    --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
    "$sub" "host=$PFX-$site user=postgres password=$PW dbname=portal_registry sslmode=disable" "$@"
}

reg_render() { # reg_render <site> <dir>   the portal's renderACL at that site, into <dir>/config.json5
  # The router config starts as portal-schema/router-base.json5; acl.Render adds
  # each approved org of that site's registry that the config does not hold yet.
  mkdir -p "$2/rocksdb"
  [[ -f "$2/config.json5" ]] || cp "$HERE/portal-schema/router-base.json5" "$2/config.json5"
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
    -v "$2:/router" --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
    render "host=$PFX-$1 user=postgres password=$PW dbname=portal_registry sslmode=disable" /router/config.json5 /router/rocksdb
}

reg_api() { # reg_api <site> <METHOD> <path> [json]  -> "<http status> <error code>", the code "-" when none
  # One request to the portal's own routes at that site, as the operator
  # (harness-schema call): the handler, the registry and the store's triggers
  # as a deployment runs them. The error's message is left in $SCRATCH/reg_api.message.
  local out
  out="$(docker run --rm --network "$NET" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
    --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
    call "host=$PFX-$1 user=postgres password=$PW dbname=portal_registry sslmode=disable" "$2" "$3" ${4:+"$4"})"
  sed -n 2p <<<"$out" > "$SCRATCH/reg_api.message"
  head -1 <<<"$out"
}

reg_portal() { # reg_portal <site> <command> [args ...]   the portal's own code at that site: harness-schema <command> <dsn> [args]
  local s="$1" c="$2"; shift 2
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
    --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
    "$c" "host=$PFX-$s user=postgres password=$PW dbname=portal_registry sslmode=disable" "$@"
}

reg_rerender() { # reg_rerender <site> <dir>   the portal's periodic render (KeepACLRendered) at that site, into <dir>/config.json5
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/harness-schema:/usr/local/bin/harness-schema:ro" \
    -v "$2:/router" --entrypoint /usr/local/bin/harness-schema "$IMAGE" \
    rerender "host=$PFX-$1 user=postgres password=$PW dbname=portal_registry sslmode=disable" /router/config.json5 /router/rocksdb
}
con() { # con <site> <METHOD> <path> [json]   the console's machine API, with the runner's token
  local port="CONSOLE_PORT_$1"
  curl -fsS -X "$2" "http://127.0.0.1:${!port}$3" -H "Authorization: Bearer $CONSOLE_TOKEN" \
    -H 'Content-Type: application/json' ${4:+-d "$4"}
}
con_status() { # con_status <site> <METHOD> <path> [json]  -> "<http status> <error code>", the code "-" when none
  # For a write the scenario expects may be refused: con fails on any 4xx.
  # CON_TOKEN set on the call picks another operator principal (con_decide).
  local port="CONSOLE_PORT_$1" out code
  out="$(curl -sS -o "$SCRATCH/con_status.body" -w '%{http_code}' -X "$2" "http://127.0.0.1:${!port}$3" \
    -H "Authorization: Bearer ${CON_TOKEN:-$CONSOLE_TOKEN}" -H 'Content-Type: application/json' ${4:+-d "$4"})"
  code="$(jq -r '.error.code // "-"' "$SCRATCH/con_status.body" 2>/dev/null || echo -)"
  echo "$out $code"
}
con_intake() { # con_intake <site> <handle> <email> [env]  -> the id of a new proposal filed at that site, not yet decided
  local body id
  body="$(jq -cn --arg h "$2" --arg e "$3" --arg env "${4:-$CONSOLE_ENV}" '{env: $env, manifest: {
    identity: {handle: $h, email: $e, name: $h, status: "active", added_by: "admin@example.org"},
    affiliation: {id: "harness-unit", kind: "organic", nation: "USA"},
    netbird: {enabled: true, sites: [$env], role: "peer", usage_limit: 1, auto_groups: ["OBSERVER"]},
    ory_site: {enabled: true, sites: [$env], groups: [], credentials: {password: true, passkey: false}},
    ory_idp: {enabled: false, sites: [], groups: [], fido2_required: false},
    zenoh: {enabled: false}}}')"
  id="$(con "$1" POST /api/onboard/intake "$body" | jq -r .id)"
  [[ -n "$id" && "$id" != null ]] || { echo "con_intake: the console at site $1 returned no proposal id" >&2; return 1; }
  echo "$id"
}
con_admit() { # con_admit <site> <handle> <email> [env]  -> the proposal id, sponsor-approved and approved at that site
  local id
  id="$(con_intake "$1" "$2" "$3" "${4:-}")"
  con "$1" POST "/api/onboard/proposals/$id/sponsor-approve" '{}' >/dev/null
  con "$1" POST "/api/onboard/proposals/$id/approve" '{}' >/dev/null
  echo "$id"
}

con_opkey_request() { # con_opkey_request <site> <handle>  -> "<http status> <error code> <request id>", filed by the runner's principal
  local st id
  st="$(con_status "$1" POST /api/onboard/operator-keys \
    "$(jq -cn --arg h "$2" --arg env "$CONSOLE_ENV" '{handle: $h, env: $env, reason: "partition harness"}')")"
  id="$(jq -r '.id // "-"' "$SCRATCH/con_status.body" 2>/dev/null || echo -)"
  echo "$st $id"
}
con_decide() { # con_decide <site> <operator key id> <approve|revoke>  -> "<http status> <error code>", by the second principal
  CON_TOKEN="$CONSOLE_DECIDER_TOKEN" con_status "$1" POST "/api/onboard/operator-keys/$2/$3" '{}'
}
opkey_file() { # opkey_file <site> <handle>  -> the sha256 of the handle's key file in that site's key directory, or "absent"
  local f="$WORK/operator-keys-$1/$2.key"
  if [[ -f "$f" ]]; then sha256sum < "$f" | cut -c1-64; else echo absent; fi
}

reg_tool() { # reg_tool <site> <dir> <tool> <args ...>   a portal command-line tool, built from this tree, run against
  # that site's registry with <dir> mounted at /work; its DSN is $DSN in the arguments. Prints its output; its exit status.
  local site="$1" dir="$2" tool="$3" dsn a args=()
  shift 3
  dsn="host=$PFX-$site user=postgres password=$PW dbname=portal_registry sslmode=disable"
  for a in "$@"; do args+=("${a//\$DSN/$dsn}"); done
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -v "$WORK/$tool:/usr/local/bin/$tool:ro" \
    -v "$dir:/work" --entrypoint "/usr/local/bin/$tool" "$IMAGE" "${args[@]}" 2>&1
}

# Slots, ranges and a slot's enrolment record (schema version 10). The
# harness's portal databases record no site name, so a scenario about an
# owner-site class names each site and its hub in its seed (reg_sites); the
# harness resets every declared table after each scenario, these included.
reg_sites() { # reg_sites   each site records its own name and site_a as its hub (SetSite, SetHub)
  local s
  for s in a b; do
    reg "$s" "INSERT INTO portal_site (singleton, site, set_at, hub) VALUES (true, 'site_$s', $(now_s), 'site_a')
              ON CONFLICT (singleton) DO UPDATE SET site = EXCLUDED.site, set_at = EXCLUDED.set_at, hub = EXCLUDED.hub;
              INSERT INTO portal_hub_views (site, hub, set_at) VALUES ('site_$s', 'site_a', $(now_s))
              ON CONFLICT (site) DO UPDATE SET hub = EXCLUDED.hub, set_at = EXCLUDED.set_at;" >/dev/null
  done
}
reg_hub_pool() { # reg_hub_pool <n>   n free slots at the hub, as InitializeSlotPool writes them
  reg a "INSERT INTO slots (slot_id, idx) SELECT 'slot-$RUN-' || i, i FROM generate_series(0, $1 - 1) i;" >/dev/null
}
reg_ranges() { # reg_ranges <site:lo-hi> ...   the hub's slot ranges, as ApplySlotRanges writes them at the hub
  local r
  for r in "$@"; do
    reg a "INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_${r%%:*}', $(cut -d: -f2 <<<"$r" | cut -d- -f1), ${r##*-});" >/dev/null
  done
}
reg_claim_idx() { # reg_claim_idx <site> <system>  -> the claimed slot's idx   AllocateSlot: the first free slot this site may claim
  reg "$1" "UPDATE slots SET assigned_to = '$2', assigned_at = $(now_s), revoked_at = NULL,
                   assignment_id = gen_random_uuid()::text, generation = generation + 1,
                   enrolled_by = NULL, node_class = NULL, autonomy = NULL, affiliation = NULL,
                   workloads = NULL, enrolled_at = NULL
             WHERE slot_id = (SELECT slot_id FROM slots WHERE assigned_to IS NULL AND portal_slot_claimable(idx)
                               ORDER BY idx LIMIT 1)
            RETURNING idx;"
}
reg_slot_at() { # reg_slot_at <site> <idx>  -> the slot id at that index
  reg "$1" "SELECT slot_id FROM slots WHERE idx = $2 AND slot_id LIKE 'slot-$RUN-%';"
}
reg_do() { # reg_do <site> <word> <sql>  -> word, or "refused: <reason>"
  local out
  if out="$(reg "$1" "$3" 2>&1)"; then
    echo "$2"
  else
    echo "refused: $(grep -E 'ERROR' <<<"$out" | sed -E 's/^.*ERROR: *//' | paste -sd ' ' -)"
  fi
}
reg_enrol() { # reg_enrol <site> <slot id> <custodian>  -> enrolled | refused: ...   RecordMachineEnrollment
  reg_do "$1" enrolled "SELECT portal_enrol_slot('$2', '$3', 'SENSOR', 'manual', 'unit-x', '');"
}
reg_restamp() { # reg_restamp <site> <slot id> <custodian>  -> restamped | refused: ...   RestampMachineCustody
  reg_do "$1" restamped "SELECT portal_restamp_slot('$2', '$3', 'SENSOR', 'manual', 'unit-x', '', 'harness-operator');"
}
reg_reallocate() { # reg_reallocate <site> <slot id> <system>   RevokeSlot, then AllocateSlot of the same slot
  reg "$1" "UPDATE slots SET assigned_to = NULL, assigned_at = NULL, revoked_at = $(now_s), generation = generation + 1
             WHERE slot_id = '$2';
            UPDATE slots SET assigned_to = '$3', assigned_at = $(now_s), revoked_at = NULL,
                   assignment_id = gen_random_uuid()::text, generation = generation + 1,
                   enrolled_by = NULL, node_class = NULL, autonomy = NULL, affiliation = NULL,
                   workloads = NULL, enrolled_at = NULL, identity_id = NULL
             WHERE slot_id = '$2';" >/dev/null
}
con_ledger() { # con_ledger <site> <kind> <subject>  -> ledger rows for that subject (design §3.1 class 3)
  # The design gives the console's onboard database the ADR 1193 ledger,
  # goat_revocations; a database without one has no ledger, and the answer says so.
  if [[ "$(cdb "$1" "SELECT to_regclass('goat_revocations') IS NOT NULL;")" != t ]]; then
    echo "no ledger: id_console_onboard has no goat_revocations"; return 0
  fi
  cdb "$1" "SELECT count(*) FROM goat_revocations WHERE kind = '$2' AND subject_id = '$3';"
}
con_submit() { # con_submit <site> <token> <email>  -> "<http status> <error code>" of the public intake submit
  con_status "$1" POST /public/onboard/submit "$(jq -cn --arg t "$2" --arg e "$3" '{token: $t, submission: {
    name: "Harness Candidate", email: $e, organization: "Harness Org", nationality: "CAN", tier: "browse"}}')"
}

queue_entries() { # queue_entries <site> <db> <table> <value>  -> resolution-queue entries for that value (design §3.1 class 4)
  # The queue reads the value_collisions view of the store's database; a store
  # without one has no queue, and the answer says so.
  if [[ "$(q "$1" "$2" "SELECT to_regclass('value_collisions') IS NOT NULL;")" != t ]]; then
    echo "no queue: $2 has no value_collisions view"; return 0
  fi
  q "$1" "$2" "SELECT count(*) FROM value_collisions WHERE table_name = '$3' AND value = '$4';"
}

runner_cycle() { # runner_cycle <site>   one poll cycle of that site's runner, then its mints are written there
  local root="$SCRATCH/runner-$1"
  mkdir -p "$root"
  docker run --rm --network "$NET" --user "$(id -u):$(id -g)" -e HOME=/work \
    -v "$RUNNER_BIN:/usr/local/bin/onboard-runner:ro" \
    -v "$HERE/mint-standin.sh:/usr/local/bin/mint-standin:ro" \
    -v "$root:/work" -e ONBOARD_API_TOKEN="$CONSOLE_TOKEN" \
    -e GOAT_SITE="site_$1" -e GOAT_HUB_SITE="$CONSOLE_HUB" -e GOAT_ISLAND_WRITE_CLASSES="$CONSOLE_WRITE_CLASSES" \
    --entrypoint /usr/local/bin/onboard-runner "$IMAGE" \
    --once --portal http://portal.invalid --onboard "http://$PFX-console-$1:8080" \
    --goat-bin /usr/local/bin/mint-standin --repo-root /work --runner-id "onboard-runner-site_$1" \
    --only-env "$CONSOLE_ENV" > "$SCRATCH/runner-$1.log" 2>&1
  admin_stores_apply_mints "$1" "$root/mints.tsv"
  admin_stores_apply_revokes "$1" "$root/revokes.tsv"
  rm -f "$root/mints.tsv" "$root/revokes.tsv"
}

admin_stores_apply_revokes() { # admin_stores_apply_revokes <site> <revokes.tsv>   each revoke's NetBird and Kratos writes
  # The Kratos write is the one the runner makes at a replicated site
  # (GOAT_KRATOS_REVOKER_DSN, crates/goat-cli/src/cmd/admin.rs): goat_revoke_identity
  # as goat_identity_revoker, which records the revocation and leaves the
  # identity's credential rows alone; the guard deactivates the identity.
  local s="$1" handle id got
  [[ -f "$2" ]] || return 0
  while IFS= read -r handle; do
    nb "$s" "UPDATE setup_keys SET revoked = true, updated_at = now() WHERE name = '$handle' AND NOT revoked;" >/dev/null
    for id in $(kr "$s" "SELECT id FROM identities WHERE traits->>'name' = '$handle' AND state <> 'inactive';"); do
      got="$(docker exec -i -e PGPASSWORD="$KRATOS_REVOKER_PW" "$PFX-$s" psql -X -v ON_ERROR_STOP=1 -tAq \
        "host=127.0.0.1 port=5432 dbname=kratos user=goat_identity_revoker" \
        -c "SELECT goat_revoke_identity('$id', 'onboard-runner-$s');" 2>&1)"
      [[ "$got" == t ]] || { echo "admin_stores_apply_revokes: goat_revoke_identity at site $s for $handle: $got" >&2; return 1; }
    done
  done < "$2"
}

admin_stores_apply_mints() { # admin_stores_apply_mints <site> <mints.tsv>   each mint's NetBird key and Kratos identity
  # The identity carries metadata_public.groups, empty, as the real mint always writes it
  # (crates/goat-cli/src/cmd/admin.rs): with no groups list the console ranks a person at the platform tier.
  local s="$1" handle email key code
  [[ -f "$2" ]] || return 0
  while IFS=$'\t' read -r handle email key; do
    nb "$s" "INSERT INTO setup_keys (id, account_id, key, key_secret, name, type, created_at, expires_at, updated_at,
                                     revoked, used_times, auto_groups, usage_limit, ephemeral, allow_extra_dns_labels)
             VALUES ('$(xid)', '$ACCT', '$key', 'HARN****', '$handle', 'one-off',
                     now(), now() + interval '1 day', now(), false, 0, '[]', 1, false, false);" >/dev/null
    local port="KRATOS_ADMIN_$s"
    code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:${!port}/admin/identities" \
      -H 'Content-Type: application/json' \
      -d "$(jq -cn --arg e "$email" --arg n "$handle" --arg o "site_$s" \
            '{schema_id: "default", traits: {email: $e, name: $n}, metadata_public: {groups: []}, metadata_admin: {owner_site: $o}}')")"
    case "$code" in
      201|409) ;;  # 409: the identity is already at this site, as the native mint's Ory leg allows
      *) echo "admin_stores_apply_mints: Kratos at site $s answered $code for $email" >&2; return 1 ;;
    esac
  done < "$2"
}
