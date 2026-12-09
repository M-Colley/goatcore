---
heading: For someone contributing
title: Added: a model-based property test of the federation run journal
---

`federate/state.rs` gains a proptest that runs random sequences of the run journal's operations against a reference model and checks after every step that a resumed run skips a phase only when its last record passed with the same digests, that a killed write leaves the previous journal readable, and the journal's other invariants. A failing case's seed is committed to the test's `proptest-regressions` file when one is found. The resume rule moves into `State::passed_unchanged`, which `federate/run.rs` calls. proptest is a new dev-dependency (#2950).
