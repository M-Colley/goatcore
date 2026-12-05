---
heading: For someone deploying
title: "Fixed: `image rpi5 --step flash --yes` erases the named card without a terminal, and a read of an ejected card says why"
---

`--yes` now confirms erasing the card `--device` names, so a flash from a script
or an agent with no terminal no longer stops at `01-flash.sh`'s Enter prompt
(GB-413) before writing. With no terminal and no `--yes`, the script refuses
before it writes. On macOS the flash ejects the card after its own read-back;
`--step verify-image` on a card that is not in the reader now says that, and
asks for the card in the reader again.
