---
heading: For someone deploying
title: "Added: `goatbuilder federate rotate <partner> signing --new-seed <file>` rotates our signing key"
---

The command takes a new Ed25519 seed that the operator made by hand. It
copies the current seed beside itself as `<seed>.previous-<id>` (0600),
writes the new seed over it, and records the rotation in
`<work>/rotation.json`. It then runs phases 3 to 5: phase 3 signs our package
with the new seed, and phase 5 hands the key over to the directory with the
previous seed. The run stops at confirmation 1 with our new key to read aloud.

The command refuses, before anything changes:

- a missing new seed, a file that is not a seed, or the current seed (GB-496);
- a seed another peering also signs with, naming that peering (GB-495).

A resumed run keeps the rotation's id. The partner takes our new key in their
phase 5 with `--partner-key` and `--accept-partner-package` (ADR 1289).
