---
heading: For someone deploying
title: Fixed: join-node refuses a read-only joining site that would take the founder's dashboard audience (GB-476)
---

A joining site's `vars.yml` copied from the founder's builds `auth_audience` from
`netbird_dashboard_oidc_client_id`. Without a client id of the site's own, the audience
is the founder's, and the hub refuses to write the site's read-only dashboard client.
`join-node` now refuses that plan before any phase with GB-476 and names the line to add
to the site's group_vars: `netbird_dashboard_oidc_client_id: "netbird-dashboard-<site_id>"`.
Tutorial 2 adds the line when it copies the founder's `vars.yml`, and the hub play's own
refusal names it too (#2434).
