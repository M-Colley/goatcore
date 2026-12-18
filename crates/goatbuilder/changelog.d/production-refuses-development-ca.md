---
heading: For someone deploying
title: Added: a goatnet that declares goatnet_rung prod refuses to sign with a development CA (GB-696)
---

When a site declares `goatnet_rung: prod` in its group_vars, nothing signs with a development CA: one whose id starts with `dev-` or whose private key is an age file. `cert-sign`, `bundle-create`, `intent-sign`, `name-snapshot-sign` and `ca-init --mode dev` refuse when given the rung (`--goatnet-rung` or `GOATNET_RUNG`). `mint-site-certs.sh`, so standup's certificate phase, the goat-zenoh-portal role, the operator onboarding plays, `wg-cp0-rotate-bundles.yml` and goatbuilder's intent signing in `release` and `fastlane` read the rung from group_vars, refuse before any tool runs, and hand it to the tool. A goatnet that declares no rung is not checked. Of these tools only `bundle-create --mode prod` signs with a YubiKey today; signing with one in `cert-sign`, `intent-sign` and `name-snapshot-sign` is designed, not built, so on prod those three refuse until it is. See docs/design/internal-tls-ca.md section 4.4.
