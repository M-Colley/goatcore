---
heading: For someone deploying
title: "Added: goatbuilder bundle carries the binaries the roles download"
---

`goatbuilder bundle <env> --site <site>` now adds to the site bundle each file
the roles download for the bundle's architecture, as
`ops/scripts/bundle-binaries.py --group <site>_hosts` lists them with the
site's variables. Every download with a declared sha256 is fetched once per
digest, checked against it and stored as `bin/<sha256>`. A release asset whose
URL the role learns only at run time (goat-get, goat-docs) is fetched from the
goatnet's release mirror (`goat_release_mirror_base`) when it is set, else from
the release on GitHub. `manifest.json` names each file with its digest, URL and
destination, and lists as not in the bundle each download with no declared
address or no declared digest. A download that cannot be fetched stops the
build with GB-541, and bytes with another digest with GB-542; no
`manifest.json` is left in the output directory. (#2155)
