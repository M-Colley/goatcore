---
heading: For someone deploying
title: Fixed: a member group of a target type carries only the type's components
---

A goatnet member group that is the group of a target type declaring components (its `services:` and its phases' `component:`) now gets a `pins.yml` naming exactly those components. A goat-processors machine's group carries the runner's pin and none of the core set, and an opt-in component a type declares lands only in the groups of a type that lists it, so opting a goatnet in to goat-processors-runner no longer puts it on the core groups. `goatbuilder diff`, `verify` and `status` therefore expect the type's components on its machines alone. An opt-in component no type declares is placed goatnet-wide as before. `ops/pins/generate-pins.py` renders the same bytes.
