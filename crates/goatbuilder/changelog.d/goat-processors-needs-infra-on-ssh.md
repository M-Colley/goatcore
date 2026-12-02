---
heading: For someone deploying
title: "Changed: join-node joins a goat-processors machine only where INFRA reaches FUSION on SSH"
---

A goat-processors machine sits in its site's FUSION group and is finished and
tended over the mesh by the site's management hosts (ADR 1275 2d). `join-node
--class goat-processors` now refuses, at the run's first phase and before the
machine changes (GB-431), a site whose rule intents carry no accepted rule
letting INFRA reach FUSION on tcp 22, beside the rule letting PLATFORM-ADMIN
reach it. Add a one-way rule from INFRA to FUSION with `port_set: shell` to the
site's rule intents and apply the declared ACL (standup phase 12). Phase 15
gains the acceptance row `goat-processors-reached-by-infra-on-ssh`, which reads
the machine's SSH banner at its mesh address from the site's first management
machine.
