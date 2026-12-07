---
heading: For someone deploying
title: "Fixed: tutorial 2 passes doctor and phase 0: sites: is not drift, a pins row without ca_id_var signs, a joiner does not take the founder's SPIRE identity"
---

Tutorial 2 has you declare the founder and the joiner under the environment's `sites:` in
`ops/goatbuilder/goatbuilder.yaml`. `gen-config.py` never wrote that section, so `doctor` and
`validate` refused the file as edited by hand (GB-613), and regenerating it dropped the sites.
`gen-config.py` and goatbuilder's own comparison now carry each environment's `sites:` from the
committed file as written; every section the sources generate is still compared value for value.

A goatnet's row in `ops/pins/fleet-pins.yaml` written as tutorial 1 shows it names no `ca_id_var`,
so its intent had no `ca_id` and `intent-sign` refused it. `goatbuilder pins` and
`generate-pins.py` now read the CA id from `goat_ca_id` when the row names no key; a row that
names one is read as before.

A goatlite's rendered `spire.yml` set `fabric_health_identity_source: "spire"`. Tutorial 2 copies
that file to a joiner, and because `spire.yml` is read after `fabric-health.yml` its value overrode
the joiner's "static", so `join-node` phase 0 refused with GB-509 and named `fabric-health.yml`,
which does not fix it. The renderer and the example site now set it in a `fabric-health.yml` of its
own, and GB-509 names the file whose value wins. (#2672)
