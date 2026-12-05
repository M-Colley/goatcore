---
heading: For someone deploying
title: New: one holder changes a goatnet at a time, and every tool that changes one checks
---

`goatbuilder lock take <environment> --purpose TEXT --for 4h` takes a goatnet's mutation lock; `lock release`, `lock status` and `lock break <environment> --reason TEXT` release it, show it and break it with a recorded reason (ADR 1294). The lock is a record per environment on the `goatnet-locks` branch of the overlay's origin, written so that of two people taking it at once exactly one succeeds, and it expires on its own after at most seven days. `join-node` phase 0, the first gate of `standup`, `deploy`'s preflight and `ansible-preflight.sh` refuse to change a goatnet another holder has locked (GB-510), and refuse when the lock cannot be read (GB-517). Taking, releasing and breaking post on the session bus when it is there.
