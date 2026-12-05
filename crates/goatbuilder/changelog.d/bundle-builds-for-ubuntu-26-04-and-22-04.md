---
heading: For someone deploying
title: "Added: goatbuilder bundle --ubuntu 26.04 and --ubuntu 22.04"
---

`goatbuilder bundle --ubuntu` resolves a site's packages in the release's official
container. The containers are pinned by the digest of their multi-arch index in
`ops/goatbuilder/bundle-ubuntu.yaml`. That file named only 24.04, so a bundle for
the 26.04 or 22.04 machines the platform families declare was refused with GB-539.
It now names 26.04 (resolute) and 22.04 (jammy) as well. A test holds the file to
every release a family's model runs, except a release a model marks not supported.
