---
heading: For someone deploying
title: Added: a joining site's core node runs its own node_exporter, on its mesh address only
---

`join-node --class core` at a joining site now runs `node-exporter-deploy.yml`
for the node in phase 13, with `-e node_exporter_listen_on_mesh=true`: the
exporter listens on the node's mesh address (`mesh_ip_a`) and on no other
interface, and the play refuses a host whose mesh address is not filled in yet.
An observability machine of the site scrapes it over the mesh. Before, nothing
deployed an exporter on a joined core, so a scrape target naming it read as down.
