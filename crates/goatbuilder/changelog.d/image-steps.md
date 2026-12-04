---
heading: For someone deploying
title: "Added: image prints its step as the long-running verbs print their phases"
---

A real `goatbuilder image <model> --step <step>` prints the step's heading and
how it ended, and under `--progress json` its `step-start` and `step-finish`. A
step whose proof already holds says it is skipped; a person's step (the boot,
the encryption, the Tang binding) says it is stopped, with what the person does.
The builder's scripts that ask questions keep the terminal at every level, so
their prompts show. A real step now writes a run record; `image` without a step,
with `--check` or with `--dry-run` writes none.
