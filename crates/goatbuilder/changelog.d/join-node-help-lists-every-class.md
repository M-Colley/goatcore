---
heading: For someone deploying
title: Fixed: join-node --help lists every machine class
---

`goatbuilder join-node --help` named five machine classes under `--class`. It now names every
type this build carries, read from the same type files join-node reads, and says that a
checkout's own type files and a private overlay's are read too.
