---
heading: For someone deploying
title: "Changed: join-node --class obs at a joining site names every missing site fact before any phase (GB-454)"
---

An observability machine sits in its own inventory group, which is not under the site's group, so it takes none of the facts the site's core group carries. At a joining site, `join-node --class obs` now checks that the machine resolves each site fact its plays read — `netbird_version`, `mesh_enrollment_url`, `site_enrollment_dns`, `join_founder_site`, `site_id` and `site_dns_zone`, and `luks_passphrase_envvar` unless the machine's line carries a `router_role` — and refuses before any phase with GB-454, naming every one that is missing. Before, the run went as far as phase 9's enrolment preflight and stopped there because no NetBird client had been installed.
