---
heading: For someone deploying
title: Added: goatbuilder bundle copies a site's pinned images into one OCI layout, with a manifest
---

`goatbuilder bundle <env> --site <site> [--arch amd64] [--out DIR] [--dry-run]` copies every image the site's pins name (the stand-up's pre-pull list; on a goatlite, the lite preset's) into one OCI image layout, each by its pinned digest, with crane, and writes `manifest.json`: every image with its digest, the checkout commit, the digest of the pin table and crane's version. A copy whose digest differs from the pin is refused, and without crane nothing is written (GB-455). The package mirror and the binaries are not in the bundle yet, and the manifest says so.
