---
heading: For someone deploying
title: Fixed: standup phase 7 deploys the relay through goat-relay, whose relay reloads a renewed certificate
---

`goatbuilder standup` phase 7 on an internet goatnet ran `relay-server.yml`,
which installs no certbot deploy hook: certbot renewed the relay certificate
on disk, the NetBird relay container kept serving the one it started with, and
every relay failed when that certificate expired. Phase 7 now runs
`goat-relay-colocated.yml` on the same relay hosts: goat-relay with the hook
that re-stages a renewed certificate and restarts it, coturn STUN and rathole.
The certificate stays Let's Encrypt: by DNS-01 where the relay inventory
declares it, else by HTTP-01, as `relay-server.yml` issued it. Under either,
the deploy runs the renewal hook and fails unless goat-relay restarted and
serves the certificate on disk, and the renewal dry run proves the challenge
works; the hook fails when the restart fails.
A step before it writes `inventory/<site>-goat-relay-alias.ini` when the
overlay keeps none. On a goatnet whose relays run the NetBird relay container,
`goatbuilder standup <env> --site <site> --from 7 --to 7` replaces it on the
same certificate. `goat-standup.sh` runs the same rows. First shipped in 0.18.3. (#2692)
