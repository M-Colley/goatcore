---
heading: For someone deploying
title: "Fixed: allocate honours the edge switches written before it, and no longer takes them for a running peering"
---

The federation page has you write `goat_federation_no_directory`,
`goat_federation_ca_key_from_age` and `goat_zenoh_edge_install_certs` in a hand-written
file under `ops/ansible/group_vars/<edge_group>/` before `goatbuilder federate allocate`.
`allocate` took any such file for a peering that already runs by hand and refused it
(GB-230, `wg_listen_port 51820 -> 51823`). A hand-written file in the edge group now marks
the peering as running only when it sets one of the peering's own values (a variable
`allocate` renders into `peering-values.yml` or `peering-deployment.yml`, or the partner's
CN or the ingress or egress key expressions) or was written by
`goat federate apply`; switches alone do not. GB-230 names the files that made it count.

With `goat_zenoh_edge_install_certs` seen by `allocate`, the generated files name the paths
the edge role installs to, so phase 12 no longer stops on the role's assertions about
`<work>/pki` paths. When the switch is set after `allocate`, phase 12 is refused first with
GB-628, whose fix is to run `allocate` again rather than edit the generated files. (#2757)
