---
heading: For someone deploying
title: "Fixed: goatbuilder image rpi5 asks for root once per card, and reads a card on macOS"
---

`goatbuilder image rpi5` asks for root once per card. After a flash whose
read-back held, the next step it names is boot, not verify-image, and a run
reads the card at most once, so `--step verify-image` asks once. When sudo
asks through `SUDO_ASKPASS`, the dialog opens once: an answer that timed out or
failed ends the step instead of opening the dialog again.

On macOS, `01-flash.sh` turns Spotlight off on the boot partition as soon as it
is mounted for the copy, copies without `._` files, and unmounts it before the
read-back. `01b-verify-image.sh` no longer fails on what a Mac writes on a FAT
volume it mounts (`.Spotlight-V100`, `.fseventsd`, `.Trashes`,
`.TemporaryItems`, `.metadata_never_index`, `.DS_Store`, `._` files), and
still fails on any other extra file. It reads the card from `/dev/rdiskN` in
4 MiB blocks instead of through the buffered `/dev/diskN`, which moves
16 KB at a time.
