---
heading: For someone deploying
title: Fixed: join-node phase 0 runs at a goatlite founder before phase 3 and phase 13 have made what it read
---

`join-node`'s phase 0 no longer refuses a joining site of a goatlite founder for two
things the run itself makes later. A database with no Spock extension, or with no Spock
node yet, at the founder of a first join, one that lists no other Spock peer, is no longer
an unread one (GB-506): a goatlite founder has no Spock node until phase 13 makes it. At
any other peer, a database with no Spock node is refused. A joining site's own `<SITE>_REPLICATOR_PASS`
is shared with the founder, and phase 3 (`join-site-secrets.py`) writes it, so phase 0
takes the founder's in its place (GB-501). Tutorial 2 runs `join-node` under
`ops/scripts/with-secrets` and lists the joining site's `spire.yml`, its SPIRE federation
with the founder and `grant_keyd_standby: true`. `goatbuilder doctor` says which checkout
a goatbuilder built from source runs from (F-586), and GB-582 and GB-584 name tutorial 2's
items by title (#2595).
