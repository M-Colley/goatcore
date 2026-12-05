---
heading: For someone deploying
title: Fixed: a CA gap rotation resumes with its own --next-ca file
---

`goatbuilder federate rotate <partner> ca gap --next-ca <pem>` (with or without
`--compromised`) run again with the same file, to carry on after the partner
confirms, refused with GB-318 "--next-ca is our current CA": its first run had
already made that CA our current one. The same gap now resumes, keeping its
record; a gap that is not under way is still refused our current CA, and the CA
it replaced stays retired.
