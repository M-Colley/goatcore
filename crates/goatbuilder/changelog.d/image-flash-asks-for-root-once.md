---
heading: For someone deploying
title: "Fixed: goatbuilder image rpi5 asks for root once per step"
---

`goatbuilder image rpi5 --step flash` asks for root once. On a run with no
terminal it used to ask for each command, because sudo then keeps nothing
between calls: the unmount, the write, the read-back reads and the eject each
asked. `01-flash.sh` now runs the whole step as one root process, through
`SUDO_ASKPASS` when there is no terminal. That process writes the card, copies
the boot files, reads the card back with `01b-verify-image.sh` and unmounts or
ejects it, and the flash's exit is its proof. goatbuilder no longer reads the
card before a flash or after it. `--step verify-image` on a card you cannot
read asks once, and a card that is not there is refused before anything asks.
The Linux path changes the same way.
