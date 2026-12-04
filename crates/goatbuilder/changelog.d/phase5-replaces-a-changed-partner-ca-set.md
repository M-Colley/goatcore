---
heading: For someone deploying
title: "Added: phase 5 places a partner's changed CA set when it is confirmed, keeping the old file"
---

When a partner announces a next CA, or retires its old one (ADR 1242), their CA
file on disk holds another set than their package names. Phase 5's directory
step still never replaces that file: it holds the new set beside it as
`theirs-ca.pem.replacement`. Phase 5 places it only when this run's values
(`--partner-ca-fingerprint` once for each CA, given in this run; a `yes`
at a terminal alone does not place it)
confirm the package's set: the replacement is recorded first in the peering's
CA rotation record (`FED_CA_ROTATION_RECORD`, derived beside the CA state), and
the old file is kept as `theirs-ca.pem.replaced-<UTC time>` (0600). Without
those values, with values that differ, or for a CA this peering distrusted,
nothing moves (GB-319).
