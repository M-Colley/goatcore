---
heading: For someone deploying
title: "Changed: goat-get and goat-docs check each release asset against a digest the goatnet declares"
---
goat-get serves the goat CLI, and when enabled the SDK, kmod and octo-pod. goat-docs serves the docs. Each now downloads a release asset only if the sha256 declared for it matches. The digests are declared by release tag (`goat_get_release_sha256`, `goat_get_sdk_release_sha256`, `goat_get_kmod_release_sha256`, `goat_get_octopod_release_sha256`, `goat_docs_release_sha256`, `goat_docs_goatbuilder_release_sha256`). The roles' defaults declare them for their default tags. A goatnet that sets its own release tag declares that tag's digests in its group_vars, from the release's `SHA256SUMS`. Otherwise the role refuses before any download and names each asset that has no digest. kmod and octo-pod declare none by default, so enabling either needs its tag's digests. goat-docs no longer reads the `.sha256` file published beside its tarball.
