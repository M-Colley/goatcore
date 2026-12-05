---
heading: For someone deploying
title: "Fixed: the mesh DNS nameserver group the hub writes for a joining site names the joining site in its description"
---

The hub writes a joining site's `<site>-mesh-dns` group (`join-node` phase 13, `standup` phase 12) and passes the joining site as `mesh_dns_group_site`, so the group's description names the site whose CoreDNS replicas it lists.
