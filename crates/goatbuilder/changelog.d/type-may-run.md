---
heading: For someone deploying
title: "Added: a target type's may_run: lists components its machines may also run"
---

A target type file may list `may_run:`, components of `ops/pins/fleet-pins.yaml`
a machine of the type may also run. `join-node` does not install them;
`goatbuilder deploy --component <c> --group <group>` puts one on a machine. The
type's member group carries their pins beside its own components'. The network
tap lists first-bite, so `goatbuilder pins` and `ops/pins/generate-pins.py` render
`first_bite_release` into a tap's group and `deploy` finds it there.
