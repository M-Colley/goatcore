---
heading: For someone deploying
title: New: standup --bundle and join-node --bundle load a site bundle's images on the hosts
---

`goatbuilder standup --bundle DIR` and `goatbuilder join-node --bundle DIR` take a bundle from `goatbuilder bundle`. Its images are loaded on each host before the image pre-pull, which then pulls only what the bundle lacked; the result names each image that was fetched. A bundle built for another site is refused before phase 1 (GB-458). `goat-standup.sh --bundle DIR` does the same.
