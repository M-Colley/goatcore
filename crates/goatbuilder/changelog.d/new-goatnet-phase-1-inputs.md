---
heading: For someone deploying
title: "Fixed: a new goatnet can supply what standup's phase 1 asks for"
---

Phase 1 refuses a run without `OWNER_EMAIL` and `PLATFORM_ADMIN_SSH_PUBKEYS`, and a
site's leaf certificates need the goatnet's CA. A new goatnet had no way to learn
either variable from `goatbuilder secrets init`, and GB-071's printed fix failed
when no CA existed yet.

- `goatbuilder secrets init` writes both variables into the env file and lists them
  as `OPERATOR` values. `PLATFORM_ADMIN_SSH_PUBKEYS` is filled from your own
  `~/.ssh/*.pub` when there is one.
- `.envrc.example` lists `OWNER_EMAIL` and says where each value comes from.
- GB-071's printed fix ends `--mint-ca-if-missing` when the site's CA root
  certificate does not exist, so the command creates the CA and then the leaf.
- Tutorial 1 section 3 creates the goatnet's CA (`mint-site-certs.sh <site> --mint-ca-only`)
  and names the two values.
