---
heading: For someone deploying
title: "Fixed: a NetBird token that does not authenticate is no longer read as a GitHub 404"
---

The error interpreter read any `HTTP 404` as `X-GH-001` (GitHub returned 404),
so a phase 12 log line such as `UNVERIFIED, token does not authenticate (HTTP 404)`
from `ops/scripts/netbird-service-identities.py` pointed at `gh`. `X-GH-001` now
matches only the `gh` CLI's own wording or a github.com URL, and the new
`X-NETBIRD-003` explains a service-identity token that NetBird management does
not authenticate, with the `--live` and `--mint` commands that check and replace it.
