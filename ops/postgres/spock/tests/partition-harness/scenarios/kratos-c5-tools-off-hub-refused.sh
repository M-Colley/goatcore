# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K7, K8, K13. Class 5: the hub-only Kratos tools refuse at a site that is
# not the hub, before they write, and run at the hub (gate rows I4, I6). The
# hub is A, as goat_hub_site records it at both sites (../run.sh); each tool
# reads that record and the site's own Spock node from the site's kratos
# database (ops/ansible/roles/ory/files/ory-site-is-hub.sh), never from its caller.
#
# Driven by: the real tools, each pointed at one site's Kratos admin API and
# Postgres, as on that site's mgmt host (ory_pg_path in ../run.sh maps the
# mgmt host's postgres-a to the site's container):
#   K7  ops/scripts/ory-group-mirror.sh add, APPLY=1
#   K8  ops/identity/backfill-verified-addresses.py, backfill-aff-trait.py,
#       backfill-authz-traits-to-metadata.py, backfill-vendor-to-org-trait.py, --apply
#   K13 the ory role's tasks/bootstrap-admin.yml (plays/ory-hub-only.yml)
# While cut off, each runs at B and refuses with GB-562; B's Kratos tables are
# then byte-for-byte what they were. After heal each runs at A and writes.
#
# Pass beyond the common conditions: every tool at B exits non-zero naming
# GB-562 and leaves B's identity tables unchanged; at A the group mirror adds
# the group, the address backfill marks the addresses verified, the bootstrap
# admin is created, and the other two backfills finish; both sites hold the
# result.

EXPECT=""
OLD="harness-old-$RUN"
NEW="harness-new-$RUN"
ADMIN_EMAIL="boot-$RUN@harness.test"
IDENTITY_TABLES=(identities identity_credentials identity_credential_identifiers
                 identity_verifiable_addresses identity_recovery_addresses)

ktools_state() { # ktools_state <site>  -> one digest of every identity table at the site
  local t
  for t in "${IDENTITY_TABLES[@]}"; do kr "$1" "SELECT t::text FROM \"$t\" t ORDER BY 1;"; done | md5sum | cut -d' ' -f1
}
ktools_run() { # ktools_run <site> <label> <command...>  -> output in $SCRATCH/<site>-<label>.out, exit in .rc
  local s="$1" label="$2" port="KRATOS_ADMIN_$1" rc=0; shift 2
  PATH="$(ory_pg_path "$s")" KRATOS_ADMIN="http://127.0.0.1:${!port}" APPLY=1 \
    "$@" > "$SCRATCH/$s-$label.out" 2>&1 || rc=$?
  echo "$rc" > "$SCRATCH/$s-$label.rc"
}
ktools_all() { # ktools_all <site>  runs every tool at the site
  local s="$1" port="KRATOS_ADMIN_$1" url
  url="http://127.0.0.1:${!port}"
  printf '{"orgs":[{"id":"harness-unit","kind":"unit"}]}\n' > "$SCRATCH/catalog.json"
  printf '{}\n' > "$SCRATCH/trusted.json"
  # The address backfill marks only an identity whose address has a record: here
  # the two seeded identities, as an operator who confirmed them would list them.
  paste -d' ' "$SCRATCH/ids" <(printf '%s\n' "mir1-$RUN@harness.test" "mir2-$RUN@harness.test") > "$SCRATCH/confirmed"
  ktools_run "$s" mirror  bash "$REPO/ops/scripts/ory-group-mirror.sh" add "$OLD" "$NEW"
  ktools_run "$s" addr    python3 "$REPO/ops/identity/backfill-verified-addresses.py" --admin "$url" --all --confirmed "$SCRATCH/confirmed" --apply
  ktools_run "$s" aff     python3 "$REPO/ops/identity/backfill-aff-trait.py" --admin "$url" --catalog "$SCRATCH/catalog.json" --apply
  ktools_run "$s" authz   python3 "$REPO/ops/identity/backfill-authz-traits-to-metadata.py" --admin-url "$url" --trusted "$SCRATCH/trusted.json" --apply
  ktools_run "$s" vendor  python3 "$REPO/ops/identity/backfill-vendor-to-org-trait.py" --admin-url "$url" --apply
  mkdir -p "$SCRATCH/compose-$s"
  ktools_run "$s" bootadm env ANSIBLE_NOCOLOR=1 \
    ansible-playbook -i localhost, "$HERE/plays/ory-hub-only.yml" \
      -e "$(jq -cn --arg path "$(ory_pg_path "$s")" --arg p "${!port}" --arg d "$SCRATCH/compose-$s" --arg e "$ADMIN_EMAIL" \
        '{harness_tool:"bootstrap-admin", harness_path:$path, kratos_admin_host_port:($p|tonumber),
          ory_compose_dir:$d, site_id:"harness", site_dns_zone:"harness.test",
          site_admins:[{email:$e, name:"Bootstrap admin", groups:["harness-admins"]}]}')"
  # The play runs as root and leaves a root-owned password directory; the
  # harness removes its work directory as the invoking user.
  sudo -n rm -rf "$SCRATCH/compose-$s"
}

seed() {
  kratos_create a "mir1-$RUN@harness.test" "Mirror one" "{\"groups\":[\"$OLD\"]}" >  "$SCRATCH/ids"
  kratos_create a "mir2-$RUN@harness.test" "Mirror two" "{\"groups\":[\"$OLD\"]}" >> "$SCRATCH/ids"
}
write_b() {
  ktools_state b > "$SCRATCH/b-before"
  ktools_all b
  ktools_state b > "$SCRATCH/b-after"
}
after_heal() {
  ktools_all a
}

check() {
  local label ids
  for label in mirror addr aff authz vendor bootadm; do
    expect_eq "b: $label exits non-zero" "$([[ "$(cat "$SCRATCH/b-$label.rc")" != 0 ]] && echo yes || echo no)" yes
    expect_eq "b: $label names GB-562" "$(grep -c 'GB-562' "$SCRATCH/b-$label.out" | awk '{print ($1 > 0) ? "yes" : "no"}')" yes
    expect_eq "a: $label exits 0" "$(cat "$SCRATCH/a-$label.rc")" 0
  done
  expect_eq "b: identity tables unchanged by the refused tools" "$(cat "$SCRATCH/b-after")" "$(cat "$SCRATCH/b-before")"
  ids="'$(paste -sd, "$SCRATCH/ids" | sed "s/,/','/g")'"
  for s in a b; do
    expect_eq "$s: identities holding the mirrored group" \
      "$(kr "$s" "SELECT count(*) FROM identities WHERE id IN ($ids) AND metadata_public->'groups' ? '$NEW';")" 2
    expect_eq "$s: their addresses verified" \
      "$(kr "$s" "SELECT count(*) FROM identity_verifiable_addresses WHERE identity_id IN ($ids) AND verified;")" 2
    expect_eq "$s: the bootstrap admin" \
      "$(kr "$s" "SELECT count(*) FROM identities WHERE traits->>'email' = '$ADMIN_EMAIL';")" 1
  done
}
