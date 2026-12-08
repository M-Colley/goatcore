---
heading: For someone deploying
title: "Fixed: federating a goatlite stops at phase 1 when its SPIRE server publishes no bundle endpoint (GB-638)"
---

A goatlite deploys its SPIRE server with `spire_federation_enabled: false`, so it
serves no bundle endpoint. Phase 13 still wired a forward to it and reported ok,
and phase 14's `spire/refresh` then failed on both sides. Federation phase 1 now
reads the SPIRE server host's published ports (check `spire-bundle`) and refuses
with GB-638, naming the four lines of `group_vars/<site>_hosts/spire.yml` and
`goatbuilder standup <env> --site <env> --from 9 --to 9`; phase 13 checks the
same before it declares the relationship. The federation page's goatlite section
gives the step. (#2749)
