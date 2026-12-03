---
heading: For someone deploying
title: "Fixed: goatbuilder -o json federate prints one JSON document from every phase"
---

When `goatbuilder -o json federate` ran a federation verb in process (phase 4's
lint, phase 6's compose, and the other verbs phases 7 and 9 run), the verb's
report was printed on stdout before the run's JSON document, so the output did
not parse. The verb's report now goes to stderr, as phase 3's halves' already
did, and stdout holds the run's report alone. A driver reading a two-driver
peering's hand-off from `-o json` reads it at every phase.
