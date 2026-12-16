---
heading: For someone deploying
title: "Added: a streaming standby is converged through its primary"
---

A component whose primary carries its state to a streaming standby by physical
replication declares `replicated_standby: true` in `ops/pins/fleet-pins.yaml`;
`hub-authority` does. `goatbuilder deploy --verify-only`, the release ladder's
check of the rung below, and `deploy-component.sh` then count a host with no
ledger row for it as converged only when, read live, its postgres-a is in
recovery, streaming from a host of the same group, and that host's own row names
the pin. A promoted standby is not in recovery and needs a row of its own; a
standby streaming from a host that is not converged, or from no host of the
group, is not converged. (GB-373)
