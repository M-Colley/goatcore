---
heading: For someone deploying
title: "Added: rotate <partner> ca announce announces our next CA without a gap"
---

On a package v2 peering, `goatbuilder federate rotate <partner> ca announce
--next-ca <pem>` starts a planned rotation of our CA (ADR 1242). It records the
rotation first, beside our CA state, with a copy of the next CA's certificate,
then runs phases 3 to 14: our package announces the next CA
(`identity.ca_fingerprint_next`), the directory step uploads both certificates,
and phase 8 places both in `our-ca.pem`. Our leaves do not change, so data keeps
flowing. Every later run of the peering keeps announcing until the rotation
moves on. No CA key is written. Running the same announce again resumes
it; another next CA while one is under way is refused (GB-318).
