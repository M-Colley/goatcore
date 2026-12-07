---
heading: For someone deploying
title: Fixed: a new goatnet's portal installs its registry into goat_admin at phase 12
---

A new goatnet keeps its admin stores in one database, `goat_admin`. The portal image it pinned
could not install the registry into a schema of that database, so phase 12 stopped at the portal
on every new goatnet that deploys it. The portal and identity console pins move to images that
install into `goat_admin`: the portal at registry schema version 27, the console at onboarding
schema version 10. A CI check now refuses a portal pin that cannot (#2700).
