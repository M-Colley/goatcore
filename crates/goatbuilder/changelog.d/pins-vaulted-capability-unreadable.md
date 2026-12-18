---
heading: For someone deploying
title: "Fixed: a vault-encrypted capability value is written as unreadable in the intent"
---

`goatbuilder pins` and `ops/pins/generate-pins.py` write a capability var the intent tracks
whose value is vault-encrypted (`!vault`), or is a list or mapping holding a vault-encrypted
value at any depth, as `unreadable` (`vault-encrypted`); its ciphertext does not enter
`intent.json`. A value holding a Jinja expression, statement or comment (`{{`, `{%`, `{#`)
or a lookup, or a list or mapping holding one at any depth, is `unreadable` (`templated`).

A tagged scalar in a vars file is read as Ansible reads it, as a plain scalar whatever its
quoting: `!unsafe 5` and `!unsafe '5'` are the number 5, `!unsafe 012` is 10, an empty
`!unsafe` is null. A `docker_engine_image_registry` setting that is not text is refused by
its type (a list, a number), and the refusal does not show its value.
