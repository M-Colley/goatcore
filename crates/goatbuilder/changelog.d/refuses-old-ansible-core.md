---
heading: For someone deploying
title: Changed: ansible-core older than 2.19 is refused before a play runs
---

`goatbuilder doctor`, `federate` phase 1 and `ansible-preflight.sh`, which a stand-up and a deploy start their plays with, refuse an `ansible-playbook` that is ansible-core 2.18 or older, or whose release cannot be read, and name the version to install (GB-694). On those versions a template turns an unset value into an empty string, so `federate` phase 13 refused a founder's SPIRE server host that does not set `goatnet_founder`, as if it were at a joining site (GB-493), after the phases before it had run. The goatlite tutorial installs 2.20.11. (#3869)
