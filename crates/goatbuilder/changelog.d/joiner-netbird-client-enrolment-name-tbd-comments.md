---
heading: For someone deploying
title: "Fixed: a tutorial joiner gets its NetBird client, resolves its founder's enrolment name, and passes phase 12's TBD_ gate"
---

A goatlite's render now declares `netbird_version` (0.75.1, the VM harness's pin) in the site's
`vars.yml`, so a joiner that copies the founder's `vars.yml`, as tutorial 2 does, installs a NetBird
client at phase 5. `join-node` refuses a core machine whose site declares no `netbird_version` at the
run's first phase (GB-624), where phase 9 found no client (GB-332).

On a LAN founder, `join-node`'s phase 9 writes the founder's enrolment name (`netbird.<zone>`), at the
address the founder's zone file `ops/dns/<founder>/<zone>.hosts` gives it, into the joiner machine's
`/etc/hosts` before the enrolment preflight, which found the name unreachable.

Phase 12's `TBD_` gate reads values, not comments: the header of a scaffolded file ("Every TBD_ below
is a decision this scaffold refused to guess"), which tutorial 2's joiner copies, no longer fails it. (#2679)
