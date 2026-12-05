---
heading: For someone deploying
title: "Fixed: a goatnet that declares the assay probe names a missing goat before phase 12"
---

Standup's phase 12 installs on the management machine the goat-cli release of
the goat on your machine. With no goat on either, its probe script ended with no
message, and phase 12 reported no known error. The script now says `goat is not
on PATH` and how to build it, and `goatbuilder doctor` checks for goat on your
machine for every site whose group declares `assay_probe_enabled`.
