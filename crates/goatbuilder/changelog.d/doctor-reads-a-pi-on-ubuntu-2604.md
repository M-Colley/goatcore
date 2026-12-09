---
heading: For someone deploying
title: Added: doctor and image read a Raspberry Pi set up by the Ubuntu 26.04 steps
---

`goatbuilder doctor --target --live` and `goatbuilder image` read a Pi whose initramfs dracut built, whose boot files are piboot-try's two copies, whose root is named by `rd.luks.name`, and whose YubiKey is enrolled as a FIDO2 token. On a dracut initramfs a keyscript on the root's crypttab line is a fault, and a FIDO2 token needs a recovery keyslot beside it. The 24.04 path with initramfs-tools reads as before (#2985).
