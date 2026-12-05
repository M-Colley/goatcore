---
heading: For someone deploying
title: Fixed: `rotate <partner> ca announce` and `gap` read term_days from the declaration phase 3 reads
---

On a peering whose `federation.toml` goatbuilder renders (`federation_toml: rendered`),
`goatbuilder federate rotate <partner> ca announce` and `gap` measure `--next-ca` against the
`term_days` of `ops/federation/<environment>/peerings/<partner>/federation.toml`, the
declaration phase 3 offers the package from. They no longer look for a `federation.toml` in
the goat context, which such a peering does not have. `FED_DECLARATION`, when set for the
run, names the declaration for both. When the declaration cannot be read, the refusal names
the path it read.
