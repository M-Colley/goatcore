---
heading: For someone deploying
title: "Fixed: an offline goatlite run with a bundle no longer asks for downloads a goatlite never makes"
---

`goatbuilder standup --offline --bundle` on a goatlite no longer refuses
(GB-548) for the goatbuilder payload goat-get serves only when
`goat_get_goatbuilder_enabled` is true, or for the relay image archive
`goat-relay-deploy.yml` fetches: a goatlite runs neither. On a goatlite
`ops/scripts/bundle-binaries.py` is run with `--preset lite`, which marks a
playbook no goatlite runs as unselected. On every site, a role's task file
included only under a condition the site's variables make false is unselected.
