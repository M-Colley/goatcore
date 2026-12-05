---
heading: For someone deploying
title: "Added: `join-node` refuses a joining site's LAN zone that lacks the site's own sign-in name"
---

A joining site serves its own sign-in under `oauth2.<site_id>.<zone>`, and its
dashboard and every fenced surface send logins there. When the site runs its LAN
DNS, `join-node` now checks before any phase that
`ops/dns/<site_id>/<zone>.hosts` resolves that name to the node's address, and
otherwise stops with GB-584, naming the line to add. Tutorial 2 lists the site's
own names as a step before the real run.

The acceptance row `fenced-surface-oidc-client-exists` now reads the site's end
state. A site where no running container names a client reads N/A only when the
end state expects no client there; a client it expects and that is missing fails,
naming it. MinIO's console client is expected only where the site turns MinIO's
operator sign-in on (`minio_operator_idp_enabled`).
