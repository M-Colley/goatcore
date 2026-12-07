---
heading: For someone deploying
title: Fixed: goat status at a joining site reads its portal row as N/A, not a failure
---

A joining site runs no portal until the goatnet opens a write class, yet
`goat --context <joiner-site> status` probed the portal its context names
and exited 1 on `portal /api/health 404`. `ops/scripts/create-founder-identity.sh`
now records in the context why the site runs no portal (`portal_absent`, the
end-state model's gap, from the new `endstate.py not-running <site> portal`),
and `goat status` reads that portal row as N/A with the reason. Run the
script again for an existing joining-site context to add the line (#2682).
