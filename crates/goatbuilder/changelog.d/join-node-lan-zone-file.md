---
heading: For someone deploying
title: "Fixed: join-node refuses a joining site's LAN DNS without its zone file"
---

When a joining site declares its LAN DNS (`lan-coredns`), `goatbuilder join-node`
now checks, before any phase, that the zone file its play serves,
`ops/dns/<site_id>/<zone>.hosts`, is in the checkout and carries
`mgmt-<site_id>-01.<zone>`, the name the play's smoke test asks. Without it the
run stops with GB-520, which names the file and the name, instead of failing
partway through phase 13. The VM lab's two-site run now writes the joining
site's zone file.
