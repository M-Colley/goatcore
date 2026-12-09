---
heading: For someone contributing
title: Added: a model-based property test of the federation key rotation records
---

`federate/rotation.rs` gains a proptest that runs random sequences of IPsec, carrier and transport rotation starts, retire steps and phases passing against a reference model, and checks the rotation records in the working folder after every step: the IPsec ledger, the record of the rotation under way, the kept carrier and transport ids, and that every new rotation id is unused. A failing case's seed is committed in `proptest-regressions/federate/rotation.txt` (#2956).
