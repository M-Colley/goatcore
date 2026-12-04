---
heading: For someone deploying
title: "Added: phase 5 binds a partner's new signing key when both values are given"
---

When a partner changes the key that signs its package, phase 5's directory
step saves the new package at `<work>/theirs.rekey.json`, with the new key
beside it, and places nothing. Phase 5 of `goatbuilder federate <partner>` now
places that package and binds the new key only when both values read aloud on
the call are given: the new key (`--partner-key`, or typed at a terminal) and
the package's digest (`--accept-partner-package`, or `yes` at a terminal). The
package must verify under that key and name the declared partner, and a package
older than the one held is still refused (GB-308).

The old package is kept aside, the partner's line in the keyring is rewritten
with the new key, and the run journal records `partner-key-rebound` with the
old key, the new key, the digest and how each was given. Every later check
uses the new key. A missing value stops the run and a wrong one fails it
(GB-191), each named, and nothing is placed. A run without values names a
waiting re-binding and the two flags that confirm it.
