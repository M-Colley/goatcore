---
heading: For someone deploying
title: "Added: doctor --target scapegoat --live reads each scapegoat machine"
---

`doctor --target scapegoat --live` prints a row `scapegoat <machine>` for each machine
of the type: the installed scapegoat version and the release it came from, whether
`/etc/scapegoat/scapegoat.toml` is there, and whether `scapegoat.service` is running.
A machine it cannot read is UNKNOWN, never a pass.
