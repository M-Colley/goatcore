---
heading: For someone deploying
title: Fixed: retire never retires our next CA, and switch --back undoes a switch --and-retire whole
---

`goatbuilder federate rotate <partner> ca retire` now retires the CA it replaces and never the next CA, whichever CA our package names, so our current CA is never one the CA rotation record lists as retired. `rotate <partner> ca switch --back` now clears the record's `retire`: the next switch is a plain one unless it is given `--and-retire`, its retire runs phases 3 to 14, and preflight names our next CA again while the rotation is switched back. retire after a `switch --and-retire` runs no phase, and is now refused (GB-318) until that switch's phase 6 has passed since its record, as well as its phase 14; its report says that this run ran no phase and that those phases passed (#2974).
