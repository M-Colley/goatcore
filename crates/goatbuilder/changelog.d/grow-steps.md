---
heading: For someone deploying
title: "Added: grow's hand-over prints its three steps"
---

A real `goatbuilder grow` prints its hand-over as three steps: write the grown
configuration, hand the rendered files over, and remove `goatlite.yaml`, each
with its heading and how it ended, as the long-running verbs print their
phases. Under `--progress json` each step has its `step-start` and
`step-finish`. A run again after the configuration was written says that step
is skipped. A real run now writes a run record; `--dry-run` writes none.
