---
heading: For someone deploying
title: "Fixed: the identity console's sign-in name gets its router and certificate, at internet and LAN sites"
---

`goatbuilder deploy --component id-admin-console` and `join-node` now run the
site's Traefik play after the console's: `traefik-acme.yml` at a site that takes
its certificate by ACME, `lan-traefik-routes.yml` at a LAN site. The LAN Traefik
template declares the console's router at `admin.auth.<site>.<zone>`, and the
LAN `mgmt-identity` leaf and the zone files a goatlite render writes name it.
Before, Traefik served its default certificate for that name.
`lan-traefik-routes.yml` now checks that the certificate served for the name
names it and, where the site runs its LAN DNS, that the DNS answers it; it stops
with GB-641 otherwise. At a site without lan-coredns it prints that the name was
not checked in DNS, and that the site's own DNS must answer it.

A site set up before this change keeps its old leaf and zone files: nothing
rewrites them. Add the name to the manifest, move the old pair aside and mint
`--only mgmt-identity`; add the name to `ops/dns/<site>/<zone>.hosts` and re-run
`lan-coredns-deploy.yml` (at an internet site, `mesh-hosts` and
`goat-coredns.yml`); then re-run `lan-traefik-routes.yml`. The steps are in
[host-site-node-credentialing.md](../../../docs/operations/host-site-node-credentialing.md#adding-the-identity-consoles-name-to-an-existing-sites-leaf-and-zone).
(#2772)
