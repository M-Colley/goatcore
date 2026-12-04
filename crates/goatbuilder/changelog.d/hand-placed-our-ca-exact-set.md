---
heading: For someone deploying
title: "Changed: a hand-placed bundle must name exactly the agreement's CAs"
---

The `goat-zenoh-edge` role's certificate check now holds a hand-placed our-CA
file (`goat_zenoh_edge_our_ca_path`) to the same rule as the file the role
installs: exactly the CAs the agreement names for us, each once. A bundle that
also carries a root or another issuer, such as our CA named as an intermediate
beside its root, was accepted before and is now refused before anything is
written. The refusal names the file and says to supply our CA set only; replace
the bundle with our CA certificate (and, during a CA rotation, our next CA's).
