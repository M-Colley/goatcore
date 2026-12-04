---
heading: For someone deploying
title: "Changed: goatbuilder image writes the SSH keys from a key list, and refuses without one (GB-515)"
---

`goatbuilder image rpi5` now takes the SSH public keys the image lets in from
a key list, and refuses its `prerequisites`, `flash`, `verify-image` and
`boot` steps with GB-515 when there is none. Name the list once for the shell:

```bash
export GOATBUILDER_AUTHORIZED_KEYS=~/zagros-overlay/authorized_keys
```

The file holds OpenSSH public key lines, one key a line; blank lines and `#`
comments are skipped. Or give it with `--authorized-key FILE`, repeated to
merge several files (the flags win over the variable; a key in two files is
written once). The workstation's own `~/.ssh/id_ed25519.pub` is no longer put
in the image: add it to the list if it is to log in. A line that is not exactly
one public key (options before the key, an unknown type, a key that does not
decode, a quote or other unsafe character in its comment) is GB-516, naming
the file and line.

`01-flash.sh` writes every listed key into the card's `user-data` and leaves
the checkout's `user-data`, placeholder and all, as it is.
`01b-verify-image.sh` fails a card whose `user-data` authorizes a key missing
from the list or misses a listed one, and the first-boot proof adds a keys row
that fails naming any listed key the Pi's login user does not authorize. A
read of every proof and `--dry-run` need no list. The scripts run by hand
without `AUTHORIZED_KEYS_FILE` work as before.
