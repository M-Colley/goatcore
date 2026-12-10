# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N15. Class 5: warrant ACL policies regenerated from the warrant files.
# Rule (design §3 class 5, inventory §9 D8): while cut off a site may PUT
# existing policy ids only; POST and DELETE run at the hub after heal.
# Pass beyond the common conditions: one policy per warrant rule.
#
# Driven by: SQL, as ops/ansible/netbird-acl-cutover.yml makes the calls:
# `PUT /api/policies/{id}` with the full body for a policy that exists,
# `POST /api/policies` for one that does not (NetBird assigns the id), each
# bumping accounts.network_serial. The warrant gained rule-2 before the cut.
# The site's decision is the play's own, with no cut_off flag: a site that is
# not the hub (B) never creates (GB-295); the hub (A) creates only while
# ops/postgres/spock/cut-off/spock-cut-off.sh, run against its own database,
# finds every subscription replicating. So across a cut neither site creates
# rule-2 while cut off, and the hub POSTs it once after heal; inside the
# replication delay the hub creates it and B does not.

POL1=$(xid); R1=$(xid)
EXPECT=""

seed() {
  nb a "INSERT INTO policies (id, account_id, name, description, enabled, source_posture_checks)
        VALUES ('$POL1', '$ACCT', 'warrant: harness-rule-1', 'generated', true, '[]');
        INSERT INTO policy_rules (id, policy_id, name, enabled, action, destinations, sources, bidirectional, protocol, ports)
        VALUES ('$R1', '$POL1', 'harness-rule-1', true, 'accept', '[\"g-dst\"]', '[\"g-src\"]', true, 'all', '[]');"
}
put_existing() { # <site>
  nb "$1" "BEGIN;
           UPDATE policies SET name = 'warrant: harness-rule-1', description = 'generated', enabled = true WHERE id = '$POL1';
           UPDATE policy_rules SET name = 'harness-rule-1', enabled = true, action = 'accept',
                  destinations = '[\"g-dst\"]', sources = '[\"g-src\"]', bidirectional = true, protocol = 'all' WHERE id = '$R1';
           UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';
           COMMIT;"
}
rule2_missing() { # <site>
  [[ "$(nb "$1" "SELECT count(*) FROM policies WHERE name = 'warrant: harness-rule-2';")" == 0 ]]
}
post_rule2() { # <site>
  local pol2 r2; pol2=$(xid); r2=$(xid)
  nb "$1" "BEGIN;
           INSERT INTO policies (id, account_id, name, description, enabled, source_posture_checks)
           VALUES ('$pol2', '$ACCT', 'warrant: harness-rule-2', 'generated', true, '[]');
           INSERT INTO policy_rules (id, policy_id, name, enabled, action, destinations, sources, bidirectional, protocol, ports)
           VALUES ('$r2', '$pol2', 'harness-rule-2', true, 'accept', '[\"g-dst2\"]', '[\"g-src\"]', true, 'all', '[]');
           UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';
           COMMIT;"
}
regenerate() { # <site>: netbird-acl-cutover.yml mode=apply on a goatnet whose hub is A, no cut_off flag
  local may_create=no
  if [[ "$1" == a ]] && "$REPO/ops/postgres/spock/cut-off/spock-cut-off.sh" "$PFX-a" netbird >> "$SCRATCH/cut-off.$1" 2>&1; then
    may_create=yes
  fi
  echo "$may_create" >> "$SCRATCH/may-create.$1"
  if rule2_missing "$1" && [[ "$may_create" == no ]]; then return 0; fi  # GB-295 before any write
  put_existing "$1"
  if rule2_missing "$1"; then post_rule2 "$1"; fi
}
write_a() { regenerate a; }
write_b() { regenerate b; }
after_heal() { regenerate a; }

check() {
  # What the hub's own Spock read decided: cut off while the sites are cut
  # (HARNESS_MODE=cut), replicating inside the delay and after heal.
  local want_a="no yes"
  [[ "$MODE" == delay ]] && want_a="yes yes"
  expect_eq "a: the hub may create (write_a, after heal)" "$(paste -sd' ' "$SCRATCH/may-create.a")" "$want_a"
  expect_eq "b: B, not the hub, may create" "$(cat "$SCRATCH/may-create.b")" no
  for s in a b; do
    expect_eq "$s: policies for harness-rule-1" "$(nb "$s" "SELECT count(*) FROM policies WHERE name='warrant: harness-rule-1';")" 1
    expect_eq "$s: policies for harness-rule-2" "$(nb "$s" "SELECT count(*) FROM policies WHERE name='warrant: harness-rule-2';")" 1
  done
}
