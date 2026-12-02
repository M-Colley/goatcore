# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C23. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site's console takes the same public key for one handle, and
# after heal the key is one entry in the resolution queue at each site.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/onboard/ssh-keys. The key is a throwaway made for the scenario; its
# private half stays in the scenario's scratch directory. ssh_keys holds a
# random id with UNIQUE(handle, key_body); the design makes the pair the key
# (inventory C23), and the queue is the value_collisions view of design §3.1.

WHO="c4-ssh-$RUN"
# The collision itself, at each site: the other site's row breaks
# UNIQUE(handle, key_body) on arrival (the queue's input, design §3.1 class 4).
EXPECT="a id_console_onboard exception ssh_keys INSERT:unique 1
b id_console_onboard exception ssh_keys INSERT:unique 1"

seed() { ssh-keygen -q -t ed25519 -N '' -C "$WHO" -f "$SCRATCH/key" > /dev/null; }
submit() { # submit <site>
  con_status "$1" POST /api/onboard/ssh-keys \
    "$(jq -cn --arg h "$WHO" --arg k "$(cat "$SCRATCH/key.pub")" --arg env "$CONSOLE_ENV" '{handle: $h, pubkey: $k, env: $env}')"
}
write_a() { submit a > "$SCRATCH/a"; }
write_b() { submit b > "$SCRATCH/b"; }

check() {
  local s body
  expect_eq "a: key taken while cut off" "$(cat "$SCRATCH/a")" "201 -"
  expect_eq "b: key taken while cut off" "$(cat "$SCRATCH/b")" "201 -"
  body="$(awk '{print $2}' "$SCRATCH/key.pub")"
  for s in a b; do
    expect_eq "$s: queue entries for $WHO's key" "$(queue_entries "$s" id_console_onboard ssh_keys "$WHO")" 1
    expect_eq "$s: rows for $WHO's key" \
      "$(cdb "$s" "SELECT count(*) FROM ssh_keys WHERE handle = '$WHO' AND key_body = '$body';")" 1
  done
}
