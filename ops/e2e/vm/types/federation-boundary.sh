# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# federation-boundary (gate J8): the edge router machine
# of each peering. join-node builds the machine; a peering is made by
# `goatbuilder federate` from an agreement both sides approve, so phase 13 is a
# declared skip by design, and the machine then has no tunnel and peers with nobody.
# VM_FAMILY picks the family the machine declares: host-class when unset, or
# small-computer. On a small computer doctor --live's small-computer rows read the
# cloud VM as what it is, not a Pi the builder made, and fail on its board and root.
case "${VM_FAMILY:=host-class}" in
  host-class) LIVE_EXIT=0; LIVE_SAYS=() ;;
  small-computer) LIVE_EXIT=1; LIVE_SAYS=("small-computer $NODE board" "small-computer $NODE root" "is not on an encrypted device") ;;
  *) echo "vm harness: VM_FAMILY is host-class or small-computer, the families federation-boundary declares, not $VM_FAMILY" >&2; exit 2 ;;
esac
HOST_VARS="platform_family: $VM_FAMILY"
type_cases() {
  step phase-13 0 "Phase 13 · SKIP" "this machine peers with nobody until it has run" "!peering-" -- "${JOIN[@]}" --from 13 --to 13
  not_run "a peering over this machine: goatbuilder federate makes one from an agreement, and this run has no partner goatnet"
  # What the skip says, on the machine: no WireGuard interface, so no tunnel to any partner.
  step no-tunnel 0 "no wireguard interface" -- vm_ssh 'ip -o link show type wireguard | grep -q . && { ip -o link show type wireguard; exit 1; }; echo "no wireguard interface"'
  # On a small computer, doctor --live reads the machine through the family's rows.
  [ "$VM_FAMILY" = host-class ] || step doctor-live "$LIVE_EXIT" "${LIVE_SAYS[@]}" -- "${DOCTOR[@]}" --live
}
