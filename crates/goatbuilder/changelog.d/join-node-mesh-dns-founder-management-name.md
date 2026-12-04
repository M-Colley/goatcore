---
heading: For someone deploying
title: "Changed: the mesh DNS step reads the founder's management name or refuses"
---

`goatbuilder join-node` takes the founder's management API for a joining site's mesh DNS step from the founder's own group_vars only: `public_mgmt_fqdn`, else the founder's `site_dns_zone`, read from any file of the group. When the founder declares neither, join-node refuses the plan (GB-497) and names the setting to add.
