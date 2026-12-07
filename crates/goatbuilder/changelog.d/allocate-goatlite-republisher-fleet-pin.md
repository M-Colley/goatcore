---
heading: For someone deploying
title: Fixed: allocate on a grown goatlite takes the republisher's fleet pin instead of refusing with GB-232
---

`goatbuilder federate allocate` on a grown goatlite with a rendered peering
no longer refuses with GB-232 for `goat_fed_republisher_image`. The
goatlite's render declares `goat-fed-republisher` absent in
`ops/pins/lite-pins.yaml`, because its standup deploys no republisher; a
peering's phase 12 does, so the rendered core half now takes the component's
`fleet:` pin. An `absent` the deployment declares in
`ops/pins/fleet-pins.yaml` is still refused (#2670).
