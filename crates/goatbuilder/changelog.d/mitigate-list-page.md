---
heading: For someone deploying
title: Fixed: goatbuilder mitigate --list shows every stanza value and fits the page
---

A stanza value that is not text, such as a port written as a number, was left out of its row; `goatbuilder mitigate --list` now shows it as written. The page keeps each component on one line when its stanza fits 80 columns and wraps the stanza under the name when it does not.
