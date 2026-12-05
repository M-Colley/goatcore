---
heading: For someone deploying
title: "Changed: a network-jump machine needs its SPIRE trust domain before any phase, and its group carries only its own pins"
---
A network-jump machine's phase 13 mints its SPIRE join token for `spire_trust_domain`, which the spire role derives from `site_id` and `site_dns_zone` read for the machine itself. Its group is not the site's group, so it takes neither from there. `join-node --class network-jump` now refuses a run that reaches phase 13 before any phase (GB-589), naming each one the machine does not resolve, unless it resolves `spire_trust_domain`. Before, phase 13 stopped at a task whose output is hidden. Declare them in `group_vars/<site>_network_jump_hosts/vars.yml`.

A target type may list `carries:`, components whose pins its own phases read. network-jump carries `spire`, `spire-agent` and `herd-connector`, so `goatbuilder pins` writes only those three into its group's `pins.yml`, where before it wrote every image of the goatnet. Run `goatbuilder pins` and sign the goatnet's intent again.
