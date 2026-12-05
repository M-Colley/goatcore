---
heading: For someone deploying
title: "Changed: of our CA rotation's stages, only distrust is still refused"
---

`goatbuilder federate rotate <partner> ca announce`, `switch` (with `--back`),
`retire` and `gap` now run once their preconditions hold. `rotate <partner> ca
distrust` is refused with GB-189: its run is not built, and nothing is written
or run.
