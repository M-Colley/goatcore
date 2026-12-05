---
heading: For someone deploying
title: "Fixed: on macOS, `image rpi5 --step flash` leaves the card attached for `--step verify-image`"
---

On macOS the flash now ends by unmounting the card instead of ejecting it.
`/dev/diskN` stays, so `goatbuilder image rpi5 --step verify-image --device
/dev/diskN` reads the card straight after the flash, without it being taken out
and put back. The card can still be removed safely. The read writes nothing to
the card.
