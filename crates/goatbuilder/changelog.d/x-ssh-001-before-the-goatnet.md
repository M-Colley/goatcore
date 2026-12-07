---
heading: For someone deploying
title: "Fixed: a refused SSH key during standup's first phases points at your own key, not goat admin ssh-key"
---

When a standup phase from 1 to 12, or one of its background steps, stopped on `Permission denied (publickey)`, the interpreted row (X-SSH-001) offered `goat admin ssh-key`, which registers a key through a goatnet that does not exist yet. At those steps it now offers the key on your laptop instead: `ssh-add` it into the agent, name it with `IdentityFile` in `~/.ssh/config`, or put its `.pub` line on the box's user with `ssh-copy-id`. These are the steps tutorial 0 section 1 uses. From phase 13 on, and in join-node, federate and the other verbs, the row still offers `goat admin ssh-key`. `goatbuilder explain X-SSH-001` prints both lists. First shipped in 0.18.3. (#2706)
