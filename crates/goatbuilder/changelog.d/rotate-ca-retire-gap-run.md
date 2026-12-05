---
heading: For someone deploying
title: "Added: rotate <partner> ca retire and gap run"
---

`goatbuilder federate rotate <partner> ca retire`, once every leaf our hosts
present is read back under our next CA, records the rotation as retired (the
next CA now current, the old CA retired for good) and runs phases 3 to 14: our
package names one CA, and the agreement composed after the partner confirms it
drops the old one. `rotate <partner> ca gap --next-ca <pem>`, for a package v1
peering or with `--compromised`, says first that data stops from whichever side
moves first until the other has moved, records the old CA as retired at once,
and runs from phase 3; our leaves are re-issued only after the partner has
confirmed the new agreement, by the same command again (it resumes). Phase 14
passing completes the gap rotation. `--compromised` marks the record, and
announce is refused for that peering from then on.
