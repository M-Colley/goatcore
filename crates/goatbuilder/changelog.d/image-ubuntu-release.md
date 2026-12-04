---
heading: For someone deploying
title: "Added: goatbuilder image takes the Ubuntu release to build"
---

`goatbuilder image <model> --ubuntu <release>` builds that release, with the
image its model's entry pins for it: `os.golden_image` in the family file is
now one pinned image per release, and `00-prerequisites.sh` downloads the one
goatbuilder names. A release the entry does not mark built or measured is
refused before anything runs (GB-536), as is a missing `--ubuntu` where more
than one is. On the `rpi5`, 24.04 is built and needs no `--ubuntu`; 26.04's
image is pinned and its steps are not built yet.
