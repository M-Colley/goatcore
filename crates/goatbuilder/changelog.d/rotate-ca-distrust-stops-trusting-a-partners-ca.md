---
heading: For someone deploying
title: New: `rotate <partner> ca distrust` stops trusting a CA of the partner's at once
---

When a CA of the partner's may be compromised, `goatbuilder federate rotate <partner> ca distrust
--fingerprint <sha256>` stops trusting it now and never again, without waiting for the partner.
The fingerprint must be one the agreement names for the partner; one of ours is refused. The run
records the CA in the peering's CA rotation record, writes `theirs-ca.pem` without it, and the
partner CA file an edge mounts when its group names `goat_zenoh_edge_partner_ca_path` (each old
file kept beside it), and runs phases 11 to 14: the edge's partner CA file leaves it out, and
the edge role refuses it there whether it installs its certificates or mounts them, so the edge
accepts no certificate it issued. Phase 5 then refuses a package of
theirs that still names it. A distrust that leaves no CA of the partner's trusted stops the data
from the partner, and is refused unless the run passes `--data-from-partner-stops`.
`rotate <partner> ca` lists the distrusted CAs and what the partner does next.
