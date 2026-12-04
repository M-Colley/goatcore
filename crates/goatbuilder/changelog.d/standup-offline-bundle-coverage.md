---
heading: For someone deploying
title: "Added: standup --offline --bundle checks, before phase 1, that the site bundle holds everything the run needs"
---

An offline stand-up fetches nothing, so the site bundle must hold every image,
binary and package the run would download. `goatbuilder --offline standup
--bundle <dir>` now compares the bundle with the checkout before phase 1: each
image digest the site's pins name in the bundle's image layout, each download
the roles declare with a digest under `bin/<sha256>` with those bytes, and the
bundle's packages. When anything is missing it is refused (GB-548), listing
each missing item by kind and name, and no host is touched. A download with no
declared digest cannot be carried by a bundle and is listed too.

Until `goatbuilder bundle` copies binaries and packages into a bundle, every
offline run with a bundle is refused for those two kinds. A run without
`--offline` is not checked: it fetches what the bundle lacks.
