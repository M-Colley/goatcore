---
heading: For someone deploying
title: Added: join-node builds a joining site's second core as its streaming standby
---

A core whose `router_role` is B beside the joining site's A host is now built
as the site's streaming standby instead of being refused with GB-483. The site
declares `intra_site_pair: true` (GB-645 otherwise) and `spock_node_name`, the
name of the Spock node its A host already runs (GB-644 otherwise): `<site>`
for a site built with one core. Every place that derives a site's Spock node
name reads `spock_node_name` first, so declaring the pair renames no live node.
Phase 13 checks the A host's live node name, adds a SPIRE agent on the standby
attesting to the A host's server, runs the primary side of the pair on the A
host (`joiner-standby-pair.yml`), runs site-bootstrap on the standby (phase 6A
makes it a streaming copy) and checks that the A host sees it streaming
(#2829).
