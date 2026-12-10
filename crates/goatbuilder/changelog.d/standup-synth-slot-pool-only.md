---
heading: For someone deploying
title: "Fixed: standup's synthetic vendors step skips on a per-vendor portal instead of failing"
---

Phase 12 of `goatbuilder standup` and `ops/scripts/goat-standup.sh` runs
`zenoh-synth-vendors-slot-pool-deploy.yml` where `synth_vendors_enabled` is on.
That play onboards each synthetic peer into the portal's slot pool and refuses
any other portal model, so a per-vendor goatnet with synthetic vendors on
failed at phase 12. The step now runs the play only where the site's group_vars
set `portal_identity_model: per-uuid-slot-pool`. Elsewhere it says so in one
line and skips, and a per-vendor goatnet runs its synthetic vendors by hand, as
before.
