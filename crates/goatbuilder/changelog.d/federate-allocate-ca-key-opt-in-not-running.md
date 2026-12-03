---
heading: For someone deploying
title: Fixed: federate allocate no longer takes a CA-key opt-in file as a running peering
---

A hand-written file in a partner's edge group that sets only settings for the peering to come, `goat_zenoh_edge_install_certs` and now `goat_federation_ca_key_from_age`, no longer makes `goatbuilder federate allocate` treat the peering as already running and refuse it (GB-230). The CA-key opt-in can be declared before the first allocate. A file with any other key still marks the peering as running. (#1919)
