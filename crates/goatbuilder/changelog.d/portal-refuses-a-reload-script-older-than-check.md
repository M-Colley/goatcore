---
heading: For someone deploying
title: Fixed: phase 12 refuses a router host whose reload script predates --check, with GB-640
---

A portal deploy on a site whose router role is older than the portal role used
to wait out the whole load budget and stop with GB-576, because the installed
slot-fragment reload script has no `--check`. The portal role now checks the
script first and refuses with GB-640, which names the fix: deploy the router,
phase 9 (`goatbuilder standup <goatnet> --site <site> --from 9 --to 9`), then
resume with `--from 12`.
