# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P55. Class 5: a deterministic write.
# Pass beyond the common conditions (inventory §10, "One archived row"): A made
# two carriage rules. The first's end date has passed; the second's passes
# while the sites are cut off. While cut off, A lists its rules and extends the
# second before its end date, and B lists the rules after that date. After
# heal the first rule is archived as expired, with updated_at equal to its end
# date, at both sites, and the second is A's extended rule, live, at both.
#
# Driven by: SQL in the shape of the registry's ArchiveExpiredCarriageRules
# (ops/goat-zenoh-portal/internal/registry/carriage.go), which GET
# /api/carriage/rules and every rule change run first, and of
# ExtendCarriageRule, behind POST /api/carriage/rules/{id}/extend. From schema
# version 16 (portal_archive_carriage_rules) a rule past its end date reads as
# archived at every site (carriage_rules_effective), and only its owner writes
# the archive, with updated_at = the end date, so B's archive of its older
# copy of the second rule cannot undo A's extend. A store without it archives
# with its own clock at every site, as the portal did before.
#
# B archives as of a second after the second rule's end date: the archive
# takes the time as its argument, as ArchiveExpiredCarriageRules passes its
# clock. The rule's window is an hour, so set-up and replication, however long
# they take, never end it before A extends it, and B does not sleep through it
# (in delay mode the writes must finish inside the delay).

R1="cr_$(xid | cut -c1-16)"
R2="cr_$(xid | cut -c1-16)"
R2_WINDOW=3600
UNTIL="$(( $(now_s) - 60 ))"
EXPECT=""

seed() {
  reg_sites
  reg a "INSERT INTO carriage_rules (id, kind, source_org, pod_org, until, reason, granted_by, accepted_by, state, created_at, updated_at)
         VALUES ('$R1', 'named', 'src-org', 'pod-org', $UNTIL, 'made at a', 'custodian-a', 'pod-custodian', 'active',
                 $(( UNTIL - 3600 )), $(( UNTIL - 3600 ))),
                ('$R2', 'named', 'src-org', 'pod-org', $(( $(now_s) + R2_WINDOW )), 'made at a', 'custodian-a', 'pod-custodian', 'active',
                 $(now_s), $(now_s));" >/dev/null
  sync_all
}
archive() { # archive <site> [at]   ArchiveExpiredCarriageRules, by the site's clock or as of <at>
  local at="${2:-$(now_s)}"
  if [[ "$(reg "$1" "SELECT to_regproc('portal_archive_carriage_rules') IS NOT NULL;")" == t ]]; then
    reg "$1" "SELECT portal_archive_carriage_rules($at);" > /dev/null
    return
  fi
  reg "$1" "UPDATE carriage_rules SET state = 'archived', archived_at = until, archive_reason = 'expired', archived_by = 'expiry',
                   updated_at = $at
             WHERE state <> 'archived' AND until IS NOT NULL AND until <= $at;"
}
rule() { # rule <site> <id>  -> state/until/updated_at as the portal reads the rule
  local view=carriage_rules
  [[ "$(reg "$1" "SELECT to_regclass('carriage_rules_effective') IS NOT NULL;")" == t ]] && view=carriage_rules_effective
  reg "$1" "SELECT state || '/' || coalesce(archive_reason, '') || '/' || until FROM $view WHERE id = '$2';"
}
write_a() {
  archive a
  reg_do a extended "UPDATE carriage_rules SET until = 4102444800, updated_at = $(now_s)
                     WHERE id = '$R2' AND state <> 'archived' AND until > $(now_s);" > "$SCRATCH/a"
  reg a "SELECT until FROM carriage_rules WHERE id = '$R2';" > "$SCRATCH/a-until"
}
write_b() {
  local end; end="$(reg b "SELECT until FROM carriage_rules WHERE id = '$R2';")"
  archive b "$(( end + 1 ))"
}

check() {
  local s
  expect_eq "a: A extends its rule before its end date" "$(cat "$SCRATCH/a")/$(cat "$SCRATCH/a-until")" extended/4102444800
  for s in a b; do
    expect_eq "$s: expired rule $R1" \
      "$(reg "$s" "SELECT state || '/' || archive_reason || '/' || archived_at || '/' || updated_at FROM carriage_rules WHERE id = '$R1';")" \
      "archived/expired/$UNTIL/$UNTIL"
    expect_eq "$s: rule $R2 A extended" "$(rule "$s" "$R2")" "active//4102444800"
  done
}
