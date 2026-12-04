---
heading: For someone deploying
title: "Added: the directory step, admission and the peering edge carry a partner's confirmed CA set"
---

When the agreement (v2) names a partner's next CA beside its current one
(ADR 1242), phase 10 of `goatbuilder federate deploy` admits the edge with
both: their CA file must hold exactly one certificate per CA fingerprint the
agreement names for them, in any order, and that file is what it places for the
edge. A certificate missing, extra or present twice is refused (GB-194), naming
it. A v1 agreement, or one naming no next CA, is admitted with its one CA as
before.

The `goat-zenoh-edge` role's certificate check takes the same set: the partner
CA file it installs holds one CA certificate per fingerprint the agreement names
for the partner, so the partner-facing listener trusts both CAs during the
overlap. A certificate the agreement does not name is refused before anything is
written.

Phase 5's directory step places the same set: one certificate per CA
fingerprint the partner's package names, current CA first. Phase 5 tells it the
set it confirmed, and a package that names another set (its next CA changed,
added or dropped since the fingerprints were read aloud) is a new phase 5
question: nothing is placed (GB-327).

The admission summary you approve names every certificate their CA file holds,
in the file's order, each with its role (current or next), subject, fingerprint
and validity, and the approval binds to that list: a file that holds anything
else, or the same certificates in another order, is refused (GB-194) and nothing
is placed.
