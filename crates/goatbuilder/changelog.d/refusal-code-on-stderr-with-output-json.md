---
heading: For someone deploying
title: "Fixed: a coded refusal under -o json or -o yaml names its code on stderr too"
---

With `-o json` or `-o yaml`, a refusal printed only its message on stderr; its code
was in the document on stdout alone. stderr now carries the same
`(GB-NNN — goatbuilder explain GB-NNN)` line as in table mode, so a log of stderr
names the code.
