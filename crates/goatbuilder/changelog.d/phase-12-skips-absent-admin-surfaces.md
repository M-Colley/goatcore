---
heading: For someone deploying
title: "Fixed: phase 12 skips the admin surfaces fleet-pins.yaml declares absent"
---

Phase 12 plans the portal, its public intake, onboard-runner and grant-keyd through the pins, as
phase 14 plans a type's services. A component `ops/pins/fleet-pins.yaml` declares `absent: true`
for the site's group or its goatnet is a SKIPPED line naming the deviation and runs no play;
`doctor --site` no longer asks such a site for `portal_cert_sign_ca_id`, and the config preflight
no longer counts it as a site the portal renders into. `goat-standup.sh` changes alike. First
shipped in 0.18.3. (#2469)
