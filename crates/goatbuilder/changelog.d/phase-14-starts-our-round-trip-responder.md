---
heading: For someone deploying
title: Fixed: phase 14 starts our round-trip responder on our core
---

Nothing on a goatnet stood up with goatbuilder acknowledged the partner's
round-trip nonce, so phase 14's round trip failed with no acknowledgement.
Phase 14 now starts `responder.py` on our core for the partner, over the same
ssh it runs the round trip over, and leaves it running for the partner's own
phase 14; a later run keeps it, or replaces it when `responder.py` changed. Set
`FED_ACCEPTANCE_RESPONDER=0` to start your own instead (#2635).
