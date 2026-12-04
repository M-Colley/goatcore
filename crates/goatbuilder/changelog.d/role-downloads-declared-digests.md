---
heading: For someone deploying
title: "Changed: the mc client, tailscale's key, chrony_exporter and rathole are checked against declared digests"
---
The MinIO backup tier installs the mc client from its last release on GitHub (`RELEASE.2025-08-13T08-35-41Z`). It takes the build for the host's architecture and checks the release's published sha256. dl.min.io no longer serves mc, and the old task fetched the arm64 build on every host. A host whose mc has other bytes gets the pinned one. tailscale's archive key, chrony_exporter's tarball and rathole's archive are each checked against a sha256 declared for the pinned version, per architecture. A version moved without its digests now fails the download. tailscale's apt source line is written by the role rather than downloaded. (#1971)
