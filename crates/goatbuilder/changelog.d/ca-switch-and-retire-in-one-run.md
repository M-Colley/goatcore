---
heading: For someone deploying
title: "Added: goatbuilder federate rotate <partner> ca switch --and-retire switches and retires our CA in one run"
---

On a package v2 peering whose CA rotation is announced,
`goatbuilder federate rotate <partner> ca switch --and-retire` re-issues our leaves
under the next CA and drops the old CA in the same run, so each of our nodes
restarts once instead of twice. Our package and the agreement name the next CA
alone; the partner confirms them as for retire, and applies the new agreement
after our phase 14 passes. Once phase 14 has passed,
`goatbuilder federate rotate <partner> ca retire` reads the leaves back from the
running containers and, when each is issued by the next CA, records the rotation
retired without running any phase. `switch` then `retire` still work as before.
