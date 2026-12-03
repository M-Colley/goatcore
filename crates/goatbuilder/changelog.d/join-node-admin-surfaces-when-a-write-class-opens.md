---
heading: For someone deploying
title: Added: join-node runs a joining site's portal, id console and onboard-runner once the goatnet opens a write class
---

When the goatnet opens a write class (`island_write_classes`), the end-state
model no longer names the portal, the id console and the onboard-runner as
gaps at a joining site, and phase 13 at the site's core node runs
`portal-deploy.yml`, `id-admin-console-deploy.yml` and
`onboard-runner-deploy.yml`, in that order, each limited to the node. Each
credential their plays read is required in phase 3 (GB-480). The run is
refused before any phase (GB-479) when the node declares no `goatnet_site` or
the goatnet no `goatnet_hub_site`. With no class open, nothing changes: the
three stay named gaps. The NetBird dashboard stays at the admin writer.
