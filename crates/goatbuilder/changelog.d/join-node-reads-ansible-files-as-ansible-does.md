---
heading: For someone deploying
title: "Fixed: join-node --class obs on a goatlite's goatnet no longer says the taxonomy has no INFRA group"
---

`join-node` reads the site's NetBird taxonomy and ACL matrix as Ansible does: a key that appears twice keeps its last value. A goatlite named after a goatnet the checkout already lists (zagros, as in the tutorials) appends its own block after the checkout's, and `join-node` refused that whole file, so an obs machine was refused with GB-431 ("the taxonomy of zagros has no INFRA group"). A taxonomy or matrix that is not valid YAML now refuses the run with the parser's message, instead of reading as a missing group.
