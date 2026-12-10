---
heading: For someone deploying
title: "Fixed: a grown goatnet with deploy.owner passes standup's phase 1 without OWNER_EMAIL"
---

`goatbuilder grow` writes the goatlite's administrator as `deploy.owner` in
`ops/goatbuilder/goatbuilder.yaml`, and standup's bootstrap phases already used it.
Phase 1's input check reads the plan `ops/scripts/goat-standup.sh` prints, which
took the owner only from a goatlite, so a grown goatnet was refused with GB-060
"OWNER_EMAIL is required and not set". `goat-standup.sh` now plans the same owner:
`lite.admin` on a goatlite; otherwise an exported `OWNER_EMAIL`, which now wins
over `deploy.owner` in `goatbuilder standup` too; otherwise `deploy.owner`. With
neither, the refusal names both places to set it.
