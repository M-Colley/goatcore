---
heading: For someone deploying
title: Added: join-node runs a joining site's read-only NetBird dashboard, its client written at the hub
---

At a joining site whose group_vars set `netbird_dashboard_read_only: true`,
phase 13 first writes the site's public OAuth2 client,
`netbird-dashboard-<site_id>`, at the hub's Hydra
(`dashboard-oidc-client-at-hub.yml`), then runs `dashboard-deploy.yml` on the
core node, read-only, with the client at the hub and the site's management
audience. No secret is read. Before any phase the run is refused with GB-476
when the goatnet names no hub that a group of the inventory is, the site is
the hub, the site declares no `auth_audience` in its own group_vars, or a
group_vars file of the site or of `all` cannot be read. In phase 3, before
the node changes, join-node also runs the hub play check only
(`dashboard_oidc_client_check_only=true`, no call to Hydra) and stops with
GB-476 when the hub refuses: the audience or `site_id` is another site's,
the hub has no single admin writer, or the hub does not answer. The
end-state model then names no gap for the dashboard at that site; without
the flag it stays a gap.

join-node now reads `goatnet_founder` as Ansible 2.20's `bool` filter does,
as site-bootstrap already reads it: `y`, `t` and a value padded with spaces
are false, so a site that sets one of them is a joining site.
