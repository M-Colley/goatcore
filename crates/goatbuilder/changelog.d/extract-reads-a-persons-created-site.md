---
heading: For someone deploying
title: Changed: goatbuilder extract records the site that created each person
---

`goatbuilder extract` now fills a person's `created_site` from `metadata_admin.created_site`, which the identity store writes once when the identity is created and keeps when ownership moves (`docs/design/phoenix-provenance.md` §2). It reports the site id whose group_vars name the Spock node the store recorded, as it does for `owner_site`; a node that no site, or more than one site, names reads `{"unrecorded": "<reason>", "node": "<node>"}`. A person created before the store recorded it, or in a goatnet of one site, still reads `{"unrecorded": "<reason>"}`. The verb changes nothing on any host.
