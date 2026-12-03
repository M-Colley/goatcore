---
heading: For someone deploying
title: "Added: a two-driver peering's phase 14 decides the edge's checks from the edge driver's lines"
---

A peering declared `drivers: two` used to refuse every run that reached
phase 14 (GB-267). Now `goatbuilder federate <peering> --from 14` on the
controller runs its half first: acceptance fires every probe, reads no edge
log, and leaves the checks that read our edge's ACL trace pending, writing
the ids it fired to `<work>/acceptance/ids.json`. The run then stops with a
hand-off that carries that file by sha256. The edge driver runs the
hand-off's command, `goatbuilder federate <peering> --side edge --from 14
--to 14 --expect-commit <commit> --expect acceptance/ids.json=<sha256>`,
which runs `ops/federation/standup/edge-trace.sh`: it reads our edge
router's log on the edge host and writes only the lines that carry one of
those ids, inside the window the probes fired in. On the controller,
`goatbuilder federate import <peering> 14 <file> --sha256 <code>` refuses a
file for other ids, another window or with a line the filter would not keep
(GB-277), and `goatbuilder federate <peering> --from 14` decides the pending
checks from it, firing nothing again. A half that wrote no ids file gives
no hand-off (GB-344). The edge driver needs `FED_SSH_KNOWN_HOSTS`, a
known_hosts file holding the edge host's key, to read the log over ssh. Phases 12 and 13 of a two-driver peering are still
refused as not built (GB-267).
