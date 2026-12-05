---
heading: For someone deploying
title: "Changed: ca retire requires each container started after its leaf was written"
---

`goatbuilder federate rotate <partner> ca retire` requires each container
started after its leaf was written, no pending restart, and phase 14 passed
since the switch. The read-back play now records, for each leaf, the
container's start time (`docker inspect`, `State.StartedAt`), the host leaf
file's mtime and, on the edge, whether `.restart-pending` is in its
certificate directory. retire is refused, naming the leaf, when a restart is
pending, when a container started before its leaf file was written, or when
either time was not read.
