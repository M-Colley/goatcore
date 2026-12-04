---
heading: For someone deploying
title: "Added: standup --bundle and join-node --bundle install packages from the bundle"
---

With a site bundle that carries packages (`goatbuilder bundle --ubuntu`),
`standup --bundle` and `join-node --bundle` copy the bundle's `apt/` to each
host and list it as the first apt source before the first package is
installed, so the hosts install from the bundle what it holds. The hosts' own
apt still checks the archive's signature and each package's digest. In an
offline run (`--offline`) the bundle is the only apt source. After the run's
last step the source and the copy are removed and the hosts' own sources are
as they were.
