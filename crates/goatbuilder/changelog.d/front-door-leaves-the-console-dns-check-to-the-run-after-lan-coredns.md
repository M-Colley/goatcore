---
heading: For someone deploying
title: "Fixed: a LAN joiner's front door no longer stops with GB-641 before its LAN DNS is deployed"
---

At a LAN site whose signal federation is off, `join-node` runs the site's
front door (`lan-traefik-routes.yml`) in phase 13 before the site services
deploy lan-coredns, and the play's check that the site's LAN DNS answers the
identity console's name (`admin.auth.<site>.<zone>`) met nothing listening
there and stopped with GB-641. When the same run also plans the console's own
Traefik run, which comes after lan-coredns, the front door now passes
`-e lan_routes_check_console_dns=false` and prints a `goatbuilder-warning:`
line saying the name is checked later in the run; the console's Traefik run
passes `-e lan_routes_check_console_dns=true` and stops with GB-641 when the
name has no answer. A front door whose run plans no such run checks the name
itself, as does every other caller of the play. The switch is the play's own
variable: a site's group_vars or host_vars that set it are refused with
GB-642. The play's line for a site without lan-coredns now carries the
`goatbuilder-owed:` marker.
