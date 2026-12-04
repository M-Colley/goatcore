---
heading: For someone deploying
title: Added: a two-driver peering hands phase 12 to the edge driver
---

On a peering declared `drivers: two`, `goatbuilder federate` now hands phase 12
off as it does phases 1, 2, 3, 11, 13 and 14. The controller first runs the
edge router's read-only checks against our core itself
(`peering-zenoh-core-checks.yml`), then stops carrying the edge group's rendered
files, the agreement, the edge's two certificates, our CA's certificate, the
partner's CA and the checks' record, never a key. The edge driver runs
`peering-zenoh-edge.yml` alone; `goatbuilder federate import` checks that every
edge host runs the router and presents the outward leaf carried, and
`--from 12` checks our core again before the republisher runs. A later phase
12 stop that would hand the edge other certificates is refused with GB-549
(#2107).
