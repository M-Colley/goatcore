---
heading: For someone deploying
title: Added: goatbuilder bundle --sign, and a run names who signed its bundle
---

`goatbuilder bundle --sign` signs the bundle's `manifest.json` keylessly with
cosign, as you, and writes `manifest.json.sigstore.json` beside it, so whoever
receives the bundle can see who built it. The signature is optional: a run
checks each item against its own checkout and does not need it. `standup
--bundle` and `join-node --bundle` name the signer of a signature that
verifies, refuse a bundle whose signature does not verify before phase 1
(GB-621), and say a bundle with no signature is unsigned. A signing that fails
leaves the bundle complete and unsigned (GB-620) (#2654).
