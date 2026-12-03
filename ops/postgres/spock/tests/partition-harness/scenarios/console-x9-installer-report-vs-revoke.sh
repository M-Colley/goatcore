# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C24, C25. Rule X9: a runtime write to a row that also holds an admin
# decision.
# Pass beyond the common conditions (inventory §10, "SSH key revoked at both
# sites"): an approved SSH key; while cut off, A revokes it and a host's
# installer reports it installed at B; after heal the key is revoked at both
# sites.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh):
# POST /api/onboard/ssh-keys and .../approve at A before the cut, then
# .../revoke at A (RevokeSSHKey) and .../installed at B (MarkSSHKeyInstalled,
# ops/goat-id-console/internal/onboardstore/sshkeys.go), which writes the same
# ssh_keys row. The key is a throwaway made for the scenario; its private half
# stays in the scenario's scratch directory.

WHO="x9-ssh-$RUN"
# Only B logs the conflict: A applies B's later row as it arrives.
EXPECT="b id_console_onboard resolution ssh_keys update_update:keep_local 1"

seed() {
  ssh-keygen -q -t ed25519 -N '' -C "$WHO" -f "$SCRATCH/key" > /dev/null
  con a POST /api/onboard/ssh-keys \
    "$(jq -cn --arg h "$WHO" --arg k "$(cat "$SCRATCH/key.pub")" --arg env "$CONSOLE_ENV" '{handle: $h, pubkey: $k, env: $env}')" \
    | jq -r .id > "$SCRATCH/id"
  con a POST "/api/onboard/ssh-keys/$(cat "$SCRATCH/id")/approve" '{}' > /dev/null
}
write_a() { con_status a POST "/api/onboard/ssh-keys/$(cat "$SCRATCH/id")/revoke" '{}' > "$SCRATCH/a"; }
write_b() { sleep 1; con_status b POST "/api/onboard/ssh-keys/$(cat "$SCRATCH/id")/installed" '{}' > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: revoke while cut off" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: installer report while cut off" "$(cat "$SCRATCH/b")" "200 -"
  for s in a b; do
    expect_eq "$s: status of $WHO's key" "$(cdb "$s" "SELECT status FROM ssh_keys WHERE id = '$(cat "$SCRATCH/id")';")" revoked
  done
}
