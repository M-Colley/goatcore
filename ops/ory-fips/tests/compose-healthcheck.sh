#!/usr/bin/env bash
# Runs the Kratos and Hydra healthchecks of ops/compose/mgmt-host/docker-compose.ory.yml,
# read from that file as written, inside running Kratos and Hydra containers.
#
# Usage: ops/ory-fips/tests/compose-healthcheck.sh <kratos-image> <hydra-image>
#
# Each healthcheck must exit 0 once the program is ready, as Docker runs it
# (`sh -c "<CMD-SHELL string>"` in the container). The upstream images carry
# busybox wget and the FIPS images GNU wget, so the check must work with both.
# Kratos and Hydra serve /health/ready for GET only (ory/x healthx), and GNU
# wget's --spider sends HEAD, so a check written with --spider never passes on
# the FIPS images and compose never starts the services that wait on them.
# Each image is served as the role serves it: plain HTTP inside the container,
# on the ports the healthchecks name.
#
# Needs: docker, openssl, python3 with PyYAML. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
COMPOSE="$HERE/../../compose/mgmt-host/docker-compose.ory.yml"

KRATOS_IMAGE="${1:?usage: compose-healthcheck.sh <kratos-image> <hydra-image>}"
HYDRA_IMAGE="${2:?usage: compose-healthcheck.sh <kratos-image> <hydra-image>}"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"

TAG="ory-compose-health-$$"
NET="$TAG"
WORK="$(mktemp -d)"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in kratos hydra; do
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-kratos" "$TAG-hydra" "$TAG-pg" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# The healthcheck of one service, as the compose file writes it: a CMD-SHELL
# list's string, which Docker runs with `sh -c`.
healthcheck() { # <service>
    python3 - "$COMPOSE" "$1" <<'PY'
import sys, yaml
svc = yaml.safe_load(open(sys.argv[1]))["services"][sys.argv[2]]
test = svc["healthcheck"]["test"]
if not (isinstance(test, list) and len(test) == 2 and test[0] == "CMD-SHELL"):
    sys.exit(f"{sys.argv[2]}: healthcheck test is not [CMD-SHELL, <command>]: {test!r}")
print(test[1])
PY
}
KRATOS_CHECK="$(healthcheck kratos)" || die "no kratos healthcheck in $COMPOSE"
HYDRA_CHECK="$(healthcheck hydra)" || die "no hydra healthcheck in $COMPOSE"

rand() { openssl rand -hex 16; }

mkdir -p "$WORK/ory"
cat > "$WORK/ory/identity.schema.json" <<'EOF'
{"$id":"probe","$schema":"http://json-schema.org/draft-07/schema#","type":"object","properties":{"traits":{"type":"object","properties":{"email":{"type":"string","format":"email","ory.sh/kratos":{"credentials":{"password":{"identifier":true}}}}},"required":["email"],"additionalProperties":false}}}
EOF
cat > "$WORK/ory/kratos.yaml" <<'EOF'
version: v1.3.1
serve:
  public: { base_url: "http://127.0.0.1:4433/" }
  admin: { base_url: "http://kratos:4434/" }
selfservice:
  default_browser_return_url: http://127.0.0.1:4433/
  flows:
    login: { ui_url: "http://127.0.0.1:4433/login" }
    registration: { ui_url: "http://127.0.0.1:4433/registration" }
    settings: { ui_url: "http://127.0.0.1:4433/settings" }
    error: { ui_url: "http://127.0.0.1:4433/error" }
  methods:
    password: { enabled: true, config: { haveibeenpwned_enabled: false } }
identity:
  default_schema_id: probe
  schemas:
    - { id: probe, url: "file:///etc/config/identity.schema.json" }
courier:
  smtp: { connection_uri: "smtp://127.0.0.1:1025/?disable_starttls=true" }
log: { level: warning }
EOF
cat > "$WORK/ory/hydra.yaml" <<'EOF'
serve:
  public: { port: 4444 }
  admin: { port: 4445 }
urls:
  self: { issuer: "https://127.0.0.1:4444/" }
  login: https://127.0.0.1:9/login
  consent: https://127.0.0.1:9/consent
oauth2:
  hashers: { algorithm: pbkdf2 }
log: { level: warn }
EOF

PGPW="$(rand)"
SECRETS_COOKIE="$(rand)"
SECRETS_CIPHER="$(rand)"
SECRETS_SYSTEM="$(rand)$(rand)"
export POSTGRES_PASSWORD="$PGPW" SECRETS_COOKIE SECRETS_CIPHER SECRETS_SYSTEM

docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
i=0
until docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "postgres did not become ready"; sleep 1
done
for db in kratos hydra; do
    docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" >/dev/null
done

# The DSN reaches each container from this script's environment by name,
# never on a command line.
ory_run() { # <image> <db> <docker args...> -- <command...>
    image="$1"; db="$2"; shift 2
    args=()
    while [ "$1" != "--" ]; do args+=("$1"); shift; done
    shift
    DSN="postgres://postgres:${PGPW}@pg:5432/${db}?sslmode=disable" docker run "${args[@]}" --network "$NET" \
        -e DSN -e SECRETS_COOKIE -e SECRETS_CIPHER -e SECRETS_SYSTEM \
        -v "$WORK/ory:/etc/config:ro" "$image" "$@"
}

ory_run "$KRATOS_IMAGE" kratos --rm -- migrate -c /etc/config/kratos.yaml sql -e --yes >/dev/null \
    || die "kratos migrate failed"
ory_run "$HYDRA_IMAGE" hydra --rm -- migrate -c /etc/config/hydra.yaml sql -e --yes >/dev/null \
    || die "hydra migrate failed"
ory_run "$KRATOS_IMAGE" kratos -d --name "$TAG-kratos" --network-alias kratos -- serve -c /etc/config/kratos.yaml >/dev/null
ory_run "$HYDRA_IMAGE" hydra -d --name "$TAG-hydra" --network-alias hydra -- serve -c /etc/config/hydra.yaml all >/dev/null

# The compose file gives each check 30 s to start and six tries 10 s apart;
# 90 s here covers that.
for c in kratos hydra; do
    case "$c" in
        kratos) check="$KRATOS_CHECK"; image="$KRATOS_IMAGE" ;;
        hydra) check="$HYDRA_CHECK"; image="$HYDRA_IMAGE" ;;
    esac
    i=0; rc=1
    while [ "$i" -lt 90 ]; do
        rc=0; docker exec "$TAG-$c" sh -c "$check" >/dev/null 2>&1 || rc=$?
        [ "$rc" -ne 0 ] || break
        i=$((i + 1)); sleep 1
    done
    if [ "$rc" -eq 0 ]; then
        pass "$c healthcheck from the compose file exits 0 on $image ($check)"
    else
        fail "$c healthcheck from the compose file still exits $rc after 90 s on $image ($check)"
    fi
done

[ "$FAILS" -eq 0 ] || exit 1
