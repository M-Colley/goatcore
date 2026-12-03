---
heading: For someone deploying
title: "Fixed: phase 3's edge half runs on an edge driver that holds no declaration"
---

`goatbuilder federate <partner> --side edge --from 3 --to 3` and
`goatbuilder federate init --over-ssh <partner> --side edge` measure the edge half
for the federation interface the edge group declares in the checkout:
`peering_wg_interface` in its group_vars, else the goat-peering-wg role's default.
They no longer read `federation.toml`, which an edge driver does not hold, so the
edge half no longer stops with GB-144 there. The controller's core half still
checks the interface against the declaration's `[transport] interface` when it
joins the half (GB-114).
