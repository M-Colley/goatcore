---
heading: For someone deploying
title: Fixed: a joining site of a goatnet whose founder serves its zone with LAN DNS runs join-node without GB-280
---

A goatlite on one LAN serves its zone with LAN DNS and has no mesh zone, so a joining
site's mesh DNS step stopped `join-node` with GB-280. Every machine on such a goatnet,
your laptop included, resolves the zone through the founder's LAN DNS, so the joining
site's names now go into the founder's `ops/dns/<founder site_id>/<zone>.hosts` too:
`join-node` refuses a founder's file that lacks a name the joining site serves, listing
each line to add (GB-615), and phase 13 runs the founder's LAN DNS again so it serves
them. Tutorial 2 says so where it writes the joining site's names.
