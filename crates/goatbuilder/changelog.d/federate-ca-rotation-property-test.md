---
heading: For someone contributing
title: Added: a model-based property test of the CA rotation record
---

`federate/ca_stages.rs` gains a proptest that runs random sequences of `rotate <partner> ca` stages (announce, switch, switch --and-retire, switch --back, retire, gap, distrust) with random inputs, phase 14 passing and record writes killed part way, through the stages' real preconditions, the read-back check, `ca_rotation::write` and `read`, and checks the record against a reference model after every step: the stage moves only along the designed edges, a retired CA of ours never becomes current or next again, `compromised` and the partner's distrusted CAs only grow, a resumed stage keeps its id, and a killed write leaves the previous record. Each stage's record change moves, unchanged, into one pure function, `next_record`, which the stages call. A failing case's seed is committed in `proptest-regressions/federate/ca_stages.txt` (#2977).
