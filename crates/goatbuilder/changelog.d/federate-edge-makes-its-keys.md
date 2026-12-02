---
heading: For someone deploying
title: "Added: a two-driver peering's edge makes its own leaf keys, and phase 8 signs their requests"
---

For a peering declared `drivers: two`, phase 2's edge half now also makes the
edge's two peering leaf keys on the edge host. They are made under umask 077,
in goat-zenoh-edge's certificate directory, and are 0600 as made. Only their
certificate requests go back in the edge result. The edge driver's command
carries `--as <us>` so the requests are named as phase 8 derives them.

Phase 8 on the controller signs the two requests with our CA, and no edge key
is ever on the controller. It refuses (GB-313) a request with another name,
an extension, a key that is not P-256, a signature weaker than SHA-256, or a
key used before. It keeps a record of every edge key it signs beside the CA's
state, outside the working folder. A peering's `edge_key_record:` can move
the record, but only to an absolute path outside the working folder (GB-340).
Once phase 8 has signed, it leaves a marker beside the CA's state, and a
later phase 8 that finds the record missing is refused (GB-340), even from a
fresh working folder, so a lost record is never silently started again.

The edge refuses to make keys while `goat_zenoh_edge_install_certs` is off.
Rotating a two-driver peering's leaves is refused as not built (GB-267). A
peering with one driver is unchanged. (#1629)
