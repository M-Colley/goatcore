---
heading: For someone deploying
title: "Fixed: a goatlite's first standup gives phase 12 the management name phase 1 renders"
---

A goatlite's standup plans every phase before phase 1 renders its group_vars, so
phase 12's ACL play was given `netbird_mgmt_url=https://` with no host when phases
11 and 12 ran in one invocation, and failed with GB-331 until it was resumed with
`--from 12`. The plan now uses the name the render writes, `netbird.<zone>`.
