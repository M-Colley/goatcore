# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row K15. Class 5: a Hydra client play refuses at a site that is not the hub,
# before it calls Hydra, and runs at the hub (gate rows I4, I6). The hub is A,
# as goat_hub_site records it at both sites (../run.sh); the play reads that
# record and the site's own Spock node from the site's kratos database
# (ops/ansible/roles/ory/tasks/hub-only.yml), never from its caller.
#
# Driven by: the isitup-oidc-client role (plays/ory-hub-only.yml), one of the
# Hydra client writers; every writer includes the same refusal
# (ops/ci/check-hydra-client-writers.py). The harness runs Hydra at A only,
# so the play at B is given A's Hydra: a write that got past the refusal
# would show at A.
#
# Pass beyond the common conditions: the play at B exits non-zero naming
# GB-562 and hydra_client is unchanged at both sites; at A it creates the
# client, which reaches B.

EXPECT=""
CLIENT="isitup-harness-$RUN"

hclients_run() { # hclients_run <site>
  local s="$1" rc=0
  env ANSIBLE_NOCOLOR=1 \
    ansible-playbook -i localhost, "$HERE/plays/ory-hub-only.yml" \
      -e "$(jq -cn --arg path "$(ory_pg_path "$s")" --arg h "http://127.0.0.1:$HYDRA_ADMIN" --arg id "$CLIENT" \
        '{harness_tool:"isitup-oidc-client", harness_path:$path, isitup_oidc_hydra_admin:$h,
          isitup_oidc_client_id:$id, isitup_oidc_client_secret:"harness-isitup-secret-0123456789abcdef",
          site_id:"harness", site_dns_zone:"harness.test"}')" \
      > "$SCRATCH/$s.out" 2>&1 || rc=$?
  echo "$rc" > "$SCRATCH/$s.rc"
}
hclients_state() { hy "$1" "SELECT t::text FROM hydra_client t ORDER BY 1;" | md5sum | cut -d' ' -f1; }

write_b() {
  hclients_state a > "$SCRATCH/a-before"; hclients_state b > "$SCRATCH/b-before"
  hclients_run b
  hclients_state a > "$SCRATCH/a-after";  hclients_state b > "$SCRATCH/b-after"
}
after_heal() { hclients_run a; }

check() {
  expect_eq "b: the play exits non-zero" "$([[ "$(cat "$SCRATCH/b.rc")" != 0 ]] && echo yes || echo no)" yes
  expect_eq "b: the play names GB-562" "$(grep -c 'GB-562' "$SCRATCH/b.out" | awk '{print ($1 > 0) ? "yes" : "no"}')" yes
  expect_eq "a: hydra_client unchanged by the play at B" "$(cat "$SCRATCH/a-after")" "$(cat "$SCRATCH/a-before")"
  expect_eq "b: hydra_client unchanged by the play at B" "$(cat "$SCRATCH/b-after")" "$(cat "$SCRATCH/b-before")"
  expect_eq "a: the play exits 0" "$(cat "$SCRATCH/a.rc")" 0
  for s in a b; do
    expect_eq "$s: the client the hub wrote" "$(hy "$s" "SELECT count(*) FROM hydra_client WHERE id = '$CLIENT';")" 1
  done
}
