---
heading: For someone deploying
title: "Fixed: standup refuses a founder whose goat_ca_id names a different CA from its cert manifest"
---

A founder site's CA id is one value: `mint-site-certs.sh` makes the CA the site's cert manifest
names (`ca.ca_id` in `ops/enrollment/manifests/<site>-certs.yaml`), and phase 12 signs the portal's
certificate under `goat_ca_id` in the site's group_vars. When the two differ, `goatbuilder standup`,
its dry run included, now stops before phase 1 and names both files and both values (GB-617), where
before the run went on to fail at phase 12. Tutorial 1 item 6 says to set both to the same id. (#2650)
