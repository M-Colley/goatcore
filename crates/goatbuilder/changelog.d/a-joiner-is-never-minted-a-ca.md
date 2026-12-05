---
heading: For someone deploying
title: "Fixed: a joining site's leaves are signed by its founder's CA, and no CA is minted for it"
---

A joining site's certificate manifest must name its founder's CA, whose root the plays
read at `ops/enrollment/ca/<founder>/root-cert.pem`. `mint-site-certs.sh` refuses one that
names another (GB-588), and never mints a CA for a joiner, even with `--mint-ca-if-missing`:
a CA of the joiner's own would sign leaves the founder does not trust. A goatlite joiner's
phase 4 does not pass that flag. Tutorial 2 has a step that writes the joiner's manifest.
