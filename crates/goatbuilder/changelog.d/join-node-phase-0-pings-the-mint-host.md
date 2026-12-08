---
heading: For someone deploying
title: Fixed: join-node stops in phase 0, not phase 10, when the founder's first host does not answer
---

A node of any class joining a joiner site has its setup key minted in phase
10 on the first host of the founder's core group. When this machine could not
reach that host, an obs, break-glass or network-jump node's run went through
nine phases and stopped at phase 10. Phase 0 now pings that host over the
run's own inventories and transport (`ops/ansible/join-mint-host-answers.yml`)
for every class, whenever the run reaches phase 10, and stops with GB-518
before the node changes. `--via door` reaches it through the door, as phase
10 does. (#2828)
