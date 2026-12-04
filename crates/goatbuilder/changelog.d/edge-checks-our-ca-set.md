---
heading: For someone deploying
title: "Added: the peering edge checks our leaves against our own CA set"
---

When the agreement (v2) names our next CA beside the current one (ADR 1242),
the `goat-zenoh-edge` role's certificate check requires our CA file to hold
both, and accepts our leaves issued under either, naming which. When the role
installs our CA file, and when it is placed by hand, it must hold exactly the
CAs the agreement names for us; one missing or extra is refused before anything
is written. Our CA file never holds the partner's CA, and an agreement naming
one CA for both parties is refused. A v1 agreement, or one naming no next CA
for us, is checked against our one CA as before.
