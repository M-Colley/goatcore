---
heading: For someone deploying
title: "Added: rotate <partner> ca retire reads our leaves back from the running containers"
---

Once our CA's rotation is switched and the goat profile derives our next CA,
`goatbuilder federate rotate <partner> ca retire` runs
`peering-leaf-readback.yml`, which reads the edge's two leaves and the
republisher's leaf from inside the running containers. Retire is refused
(GB-318) when a read fails, when what a container reads differs from the file
on its host, or when a leaf was not read at all; it never decides on the host's
file or the controller's copy. A leaf counts as issued by our next CA only when
that CA's key signed it.
