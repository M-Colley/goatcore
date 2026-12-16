---
heading: For someone deploying
title: Added: goatbuilder endpoint-evidence verify, the evidence a machine needs before it re-enrols in an eviction
---

`goatbuilder endpoint-evidence verify <record>... --env <env> --extract <extract> --scope <sites> --compromised-since <time>` gives each `goat-endpoint-evidence/v1` record its verdict (ADR 1319 decision 6). A record is accepted when an approver on `goatnet_rebuild_approvers` signed it beside it (namespace `goat-endpoint-evidence`) for this eviction, it names this extract and one of its machines, and it records a fresh install from media whose SHA-256 is on the new `goatnet_known_good_media` list in `group_vars/all`. Any other record is held with its reason, and the verb refuses with GB-676; a TPM quote is held because attestation is not built yet. `--json` prints a `goat-endpoint-verdicts/v1` object for the import's validation record. Design: `docs/design/phoenix-endpoints.md`. The verb changes nothing.
