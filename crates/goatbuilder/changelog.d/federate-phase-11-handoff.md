---
heading: For someone deploying
title: "Added: a two-driver peering's phase 11 runs the transport on the edge driver"
---

A peering declared `drivers: two` used to refuse every run that reached
phase 11, including `goatbuilder federate deploy` (GB-267). Now the
controller stops at phase 11 with a hand-off that carries, by sha256, every
file the transport play reads from its working folder: what phase 9 rendered
for the edge group, the agreement and the partner's package. The edge driver
runs the hand-off's command, `goatbuilder federate <peering> --side edge
--from 11 --to 11 --expect-commit <commit> --expect <file>=<sha256> ...`,
which runs `peering-wg.yml` on the edge alone and writes what the interface
holds. On the controller, `goatbuilder federate import <peering> 11 <file>
--sha256 <code>` checks the interface holds exactly one peer, the key the
partner's package offers, on the link addresses phase 9 rendered, and that
the result was made at this checkout's commit from exactly what this
hand-off carries; then it records phase 11 passed. Under a deploy's approved
plan, the import first refuses (GB-188) anything the plan was made from that
changed while the run waited. The edge driver refuses a file in the rendered
folder that the hand-off did not carry. A deploy now admits the edge at
phase 10 and stops at phase 11's hand-off. A missing file to carry is
refused with a new code, GB-344. Phase 11 over ipsec-fips, phases 12 to 14,
and rotating a two-driver peering's keys are still refused as not built
(GB-267).
