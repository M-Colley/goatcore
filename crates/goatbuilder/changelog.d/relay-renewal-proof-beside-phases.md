---
heading: For someone deploying
title: "Changed: on an internet site the relay's renewal proof runs beside phases 8 to 12"
---

`goatbuilder standup` and `ops/scripts/goat-standup.sh` no longer wait in phase 7
for the relay's `certbot renew --dry-run`, a full ACME round trip. When the run
reaches phase 13, the relay tier is run with `relay_renewal_proof_later=true` and
the same proof runs as `ops/ansible/relay-renewal-proof.yml` in the background,
from the end of the relay tier; it is joined before phase 13, and a failed proof
stops the run there with GB-500, before acceptance. A run that ends before phase
13 proves renewal inside the relay tier, as before, and a resume from phase 8 to 12
runs the proof again. A run that stops before the join (a failed phase, the
person's step, Ctrl-C) stops the proof with it. `--mode sequential` joins the
proof where it starts.
