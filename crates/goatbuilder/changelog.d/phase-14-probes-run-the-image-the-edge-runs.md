---
heading: For someone deploying
title: "Fixed: phase 14's own probes run the image the edge runs, and a probe that does not start says why"
---

In a bilateral session, phase 14 starts three probes of its own on your edge host
(`FED_PROBE_LAUNCHER_OURS`). goatbuilder filled the `{{ ghcr_org }}` in the edge's
`goat_zenoh_edge_image` from `GHCR_ORG`, else goatbuilder.yaml's `repo.image_namespace`,
while the edge play fills it from `ghcr_org` in `ops/ansible/group_vars/all.yml`
(`GHCR_ORG`, else `usareur-af`). Where `repo.image_namespace` names another namespace, as
tutorial 3's `ghcr.io/example-org` does, the probes named an image that does not exist, the
registry refused `docker run`, and `refusal/acl-trace` stayed BLOCKED on both sides. The
probes' image (`FED_PL_IMAGE`) now takes `ghcr_org` as the edge play does: the edge group's
own `ghcr_org`, else group_vars/all.yml's. When it cannot be read that way, phase 14 stops
first with GB-623 naming it.

`acceptance.sh` printed the last line of a launcher's output for a probe that did not
start, which is its cleanup report (`KEY_DELETED_DRIVER=verified`). It now prints the line
that names the error, such as the docker or registry error, and the launcher's exit code. (#2776)
