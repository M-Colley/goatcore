---
heading: For someone deploying
title: "Fixed: standup phase 1 stopped on a goatlite grown to a full goatnet"
---

A goatlite grown to a full goatnet keeps its lite pin table. Standup's phase 1 config
preflight read that table's list of goatnet names as if it held pins, and stopped with
`TypeError: 'frozenset' object is not a mapping` before any host was touched. It now
reads the pins from the merged table, which already holds the goatlite's.
