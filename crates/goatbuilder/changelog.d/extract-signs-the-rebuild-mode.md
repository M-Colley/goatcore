---
heading: For someone deploying
title: "Changed: goatbuilder extract signs the rebuild's mode, and carries whether each passkey signs in alone"
---

`goatbuilder extract` now needs `--mode hygiene` or `--mode eviction` (ADR 1319
decision 1), and the mode is part of the signed file, so a rebuild cannot later
run in a weaker mode than the one declared. An eviction also takes `--scope`, the
sites presumed compromised (it names the site being rebuilt), and
`--compromised-since`, when the compromise is presumed to have begun (RFC 3339).
A mode that cannot be signed is refused before anything is read (GB-672).

Each passkey in the extract now carries `is_passwordless`, whether Kratos
registered it as a credential that signs in alone (false where Kratos recorded no
flag), which the eviction import's passkey rule reads (ADR 1319 decision 4).
