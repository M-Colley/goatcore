---
heading: For someone deploying
title: "Fixed: a goatlite's bundle built before its first run carries only the downloads that run declares"
---

`goatbuilder bundle` lists a goatlite's downloads from the values the goatlite render
writes in standup's phase 1, even when the render has not run yet. A bundle built first,
as the zero-SaaS lab and an offline install do, no longer carries the goat-docs and
goat-get downloads a goatlite turns off. A run with `--bundle` refused those with GB-570.
Each dest is rendered with the site's values, such as `site_id`.
