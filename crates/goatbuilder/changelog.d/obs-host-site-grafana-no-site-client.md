---
heading: For someone deploying
title: Fixed: a joining site's obs machine passes phase 15 when Grafana runs on it
---

At a site with an obs machine of its own, phase 15 of that machine's `join-node` failed the
acceptance row `fenced-surface-oidc-client-exists`: the end-state model expected Grafana's
sign-in client of the site's issuer, and Grafana on an obs machine signs in only at the
operator IdP, when `operator_idp_enabled` is on. The model no longer expects that client there
(#2648).
