---
heading: For someone deploying
title: Added: goatbuilder extract writes one site's records as a signed file
---

`goatbuilder extract <env> --site <site> --signer <handle> --key <path>` reads, at the goatnet's hub, the people, machine slots and processes the site owns and writes them as `<site>-<UTC time>.extract.json` (schema `goat-site-extract/v1`, canonical JSON) with a detached signature (ADR 1237 D1 and D2, `docs/design/phoenix-site-extract.md`). Each store is read in one read-only transaction and by named columns only: no password hash, TOTP secret, recovery code, upstream token, client secret, signing key, setup key or access token is ever read. A field with no record at the hub reads `{"unrecorded": "<reason>"}`. The signer must be on the goatnet's `goatnet_rebuild_approvers` list with a FIDO2 SSH key, and the signature is checked against that list before the file is reported written (GB-652). `--at-site` reads the site's own stores instead. A goatnet whose NetBird holds any mesh peer is refused (GB-651): no record yet says which site a peer belongs to. The verb changes nothing on any host.
