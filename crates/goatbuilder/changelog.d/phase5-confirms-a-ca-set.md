---
heading: For someone deploying
title: "Added: phase 5 confirms a partner's announced next CA with its own fingerprint"
---

When a partner on package v2 announces the CA that will issue its leaves next
(ADR 1242), phase 5 of `goatbuilder federate <partner>` reads both CA
fingerprints aloud and confirms each: `--partner-ca-fingerprint` is given once
for each, in any order, and each certificate must be in their CA file. A
fingerprint missing, extra or not in their package is refused (GB-191), naming
it. The confirmation records the set, and the checks before each later phase
hold it. A v1 partner, or a v2 partner announcing nothing, is confirmed with its
one fingerprint as before.
