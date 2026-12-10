#!/usr/bin/env bats
# ops/ci/check-compose-overlay-safety.sh: a compose call that can recreate traefik
# or management-a names every overlay the mgmt host carries. traefik depends on
# management-a in ops/compose/mgmt-host/docker-compose.yml, so `up -d traefik`
# recreates management-a too. On a LAN site, a management-a created without
# docker-compose.lan-tls.yml has no SSL_CERT_FILE, cannot trust the goatnet's own
# certificate on its JWKS fetch, and every dashboard call answers 401.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
CHECK="$REPO_ROOT/ops/ci/check-compose-overlay-safety.sh"

setup() {
  FIXTURE="$BATS_TEST_TMPDIR/repo"
  mkdir -p "$FIXTURE/ops/ansible"
}

play() {
  printf -- '- hosts: all\n  tasks:\n%s\n' "$1" > "$FIXTURE/ops/ansible/play.yml"
}

@test "an up of traefik that names the ACME overlay and not the lan-tls overlay is refused" {
  play '    - name: up
      ansible.builtin.command:
        cmd: >-
          docker compose -f docker-compose.yml -f docker-compose.acme.yml
          up -d traefik
        chdir: /opt/mgmt-host'
  run bash "$CHECK" "$FIXTURE"
  [ "$status" -eq 1 ]
  [[ "$output" == *"ops/ansible/play.yml"*"lan-tls overlay"* ]]
}

@test "a one-line up of management-a from the base file alone is refused" {
  play '    - name: up
      ansible.builtin.command:
        cmd: docker compose -f /opt/mgmt-host/docker-compose.yml up -d management-a'
  run bash "$CHECK" "$FIXTURE"
  [ "$status" -eq 1 ]
  [[ "$output" == *"recreates management-a"*"lan-tls overlay"* ]]
}

@test "a call naming both overlays, a call scoped to other services, and a bare call pass" {
  play '    - name: both overlays
      ansible.builtin.command:
        cmd: >-
          docker compose -f docker-compose.yml
          {% if a.stat.exists %}-f docker-compose.acme.yml{% endif %}
          {% if l.stat.exists %}-f docker-compose.lan-tls.yml{% endif %}
          up -d traefik
    - name: other services
      ansible.builtin.command:
        cmd: docker compose -f docker-compose.yml -f docker-compose.ory.yml up -d --no-deps kratos hydra
    - name: bare
      ansible.builtin.command:
        cmd: docker compose up -d management-a
        chdir: /opt/mgmt-host'
  run bash "$CHECK" "$FIXTURE"
  [ "$status" -eq 0 ]
}

@test "the repository's own plays pass" {
  run bash "$CHECK" "$REPO_ROOT"
  [ "$status" -eq 0 ]
}

@test "lan-traefik-routes pins the overlay for bare calls and re-ups a management-a that lacks the trust" {
  command -v python3 >/dev/null || skip "python3 not installed"
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  run python3 - "$REPO_ROOT/ops/ansible/lan-traefik-routes.yml" <<'PY'
import sys, yaml
tasks = yaml.safe_load(open(sys.argv[1]))[0]["tasks"]
def task(word):
    found = [t for t in tasks if word in t.get("name", "")]
    assert found, f"no task named with {word!r}"
    return found[0]
pin = task("pin COMPOSE_FILE")["ansible.builtin.lineinfile"]
assert pin["path"].endswith("/.env"), pin
assert "docker-compose.lan-tls.yml" in pin["line"], pin
read = task("read management-a's trust")
reup = task("re-up traefik + management-a")
assert read["register"] in reup["when"], reup["when"]
print("ok")
PY
  [ "$status" -eq 0 ]
  [ "$output" = "ok" ]
}
