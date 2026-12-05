---
heading: For someone deploying
title: "Added: rotate <partner> ca switch re-issues our leaves under our next CA"
---

After an announce, once the agreement both sides confirmed names our next CA
and the announce run's phase 14 has passed, `goatbuilder federate rotate
<partner> ca switch` records the switch, then runs phases 8 to 14: phase 8
re-issues our peering leaves under the next CA, and phases 10 and 12 install
them (ADR 1242). The partner already trusts both CAs, so the only interruption
is the edge and republisher restart. Phase 8 reads the CA key the usual way
(`FED_CA_KEY`, or the age-encrypted key when opted in), and it must be the next
CA's. Every later run checks our leaves against the next CA.
