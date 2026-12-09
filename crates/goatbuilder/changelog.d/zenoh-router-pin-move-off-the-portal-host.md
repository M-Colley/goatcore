---
heading: For someone deploying
title: Fixed: a pin move on a data router that is not the portal's host deploys again
---

In per-uuid-slot-pool mode, `goatbuilder deploy --component zenoh-router` on a router with no portal beside it (an A/B pair's router B, or a site router) stopped at the "fragment is missing" guard even when no slot named a certificate. Such a router whose slots are all unassigned now renders them unassigned again; `goatbuilder deploy`, its play rollback, the release deploy and `ops/scripts/deploy-component.sh` ask for that on every run of `zenoh-deploy.yml`. A slot that names a certificate is still refused there (#2995).
