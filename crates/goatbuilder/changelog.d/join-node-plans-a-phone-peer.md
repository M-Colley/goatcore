---
heading: For someone deploying
title: "Added: `join-node --class phone-peer` plans a phone that is a mesh peer, not a replication member"
---

A new machine type, `phone-peer` (`ops/goatbuilder/targets/phone-peer.yaml`),
is the Linux VM on an Android phone as a node at a site with its own Zenoh
router and node exporter, and no Postgres, Spock slot, NetBird management or
signal, Kratos, Hydra or admission audit. `goatbuilder join-node <env> --site
<site> --node <node> --class phone-peer --via usb --dry-run` plans it: phase 1
reaches the phone over USB and phase 2 prepares and checks its VM, as for
`--class phone`; phase 13 runs only the node's router and exporter, in the
group `<site>_phone_peer_hosts`. The type declares no NetBird group yet, so a
run is refused at its first phase (GB-430) until it does. `--class phone` is
unchanged and is still the full core joiner. Design:
`docs/design/phone-peer-profile.md` (#2873).
