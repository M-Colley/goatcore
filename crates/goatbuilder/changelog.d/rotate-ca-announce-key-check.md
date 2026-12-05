---
heading: For someone deploying
title: "Changed: rotate <partner> ca announce checks the CA key signs under our next CA"
---

Before anything is written, `goatbuilder federate rotate <partner> ca announce`
checks that the CA key phase 8 reaches (`FED_CA_KEY`, or the opt-in age key) is
the key of `--next-ca` and signs: `mint-peering-leaves.sh --check-signing-key`
signs a throwaway request with it, verifies it, and keeps nothing. Otherwise
announce is refused (GB-318) with what the check said. The switch reads the key
by the same path, so while the rotation is announced that path reaches the next
CA's key.
