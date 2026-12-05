---
heading: For someone deploying
title: "Fixed: join-node writes a joining site's mesh DNS nameserver group at the goatnet's hub"
---

On a goatnet that names its hub (`goatnet_hub_site`), only the hub creates a NetBird
nameserver group (GB-560), and `join-node` phase 13 stopped there for every joining site.
The node's run now deploys the zone's replica and writes no NetBird object; the site's
group `<site>-mesh-dns`, its replica first and the founder's second, is then written by
`goat-coredns.yml`'s NetBird part run on the hub's group, through the hub's management.
A goatnet that names no hub keeps the single step at the node.
