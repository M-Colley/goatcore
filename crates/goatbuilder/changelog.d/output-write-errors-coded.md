---
heading: For someone deploying
title: "Fixed: an output that cannot be written, and one more uncoded error, carry a code"
---

When goatbuilder's output refuses the write, because standard output is
redirected to a full disk or to a device that takes nothing:

- `goatbuilder docs --markdown` now prints the new code GB-366 and exits 1.
  Before, it printed the system's words with no code and exited 2. A reader
  that stops early (`goatbuilder docs --markdown | head`) still ends quietly.
- The edge half of `goatbuilder federate init --side edge` prints GB-366 and
  exits 1, as it did with no code.

`goatbuilder federate deploy`'s record of a phase's baseline that cannot be
made into JSON prints GB-322. Only a defect in goatbuilder causes it. It
exits 1, as before.
