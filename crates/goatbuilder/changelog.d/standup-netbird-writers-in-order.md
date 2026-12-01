---
heading: For someone deploying
title: Fixed: in max-speed, phase 12's steps that write the NetBird account run one after another
---

`standup --mode max-speed` ran the enrolment of the site's own hosts, the service-identity mint and the account baseline in one wave, though all three write the site's NetBird account. They now run one wave after another, after the declared ACL and the INFRA peers, in the order sequential mode runs them. Each declares `writes: [netbird:site]` in `ops/goatbuilder/standup-dag.yaml`, and `standup-dag.py --check` refuses two such steps the waves could run together. The account baseline, which reloads NetBird management, runs alone in its wave, after the service-identity gate and before the portal; it declares `restarts: [netbird-management]`, and the check refuses a restarting step that shares its wave.
