---
heading: For someone deploying
title: Added: the FIPS data router can take SecP256r1MLKEM768 as its only key exchange, off by default
---

`goat_zenoh_kx_pq_only` (role goat-zenoh) and `goat_zenoh_edge_kx_pq_only` (role goat-zenoh-edge), both `false`, set `GOAT_ZENOH_KX_PQ_ONLY` for the FIPS router image. With the defaults a deploy renders the same files as before and restarts no router. When true, the core role requires `goat_zenoh_fips_variant`, and both roles fail the play unless the running router reports SecP256r1MLKEM768-only key exchange, so an older image pin is refused. A switched-on router refuses a client or partner router that does not offer SecP256r1MLKEM768: turn it on only after every one that reaches it does (ADR 1305 decision 5, step 3) (#2890).
