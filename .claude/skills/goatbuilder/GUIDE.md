# goatbuilder — human guide

> The human doorway to the `goatbuilder` skill. It points at the canonical source and does not restate it.

## When you're here

You want to stand up a site, add a machine, deploy or roll back a component, release through the ladder, federate with a partner, or read whether a goatnet is converged, with one binary.

## Where the real instructions live

- The goatbuilder book: [docs/reference/goatbuilder/](../../../docs/reference/goatbuilder/README.md).
- [docs/reference/goatbuilder/command-reference.md](../../../docs/reference/goatbuilder/command-reference.md): every verb and flag, generated from the binary by `goatbuilder docs --markdown`.
- [docs/reference/errors/](../../../docs/reference/errors/): one page per error code; `goatbuilder explain <code>` reads it.
- A one-box goatnet to try it on: [docs/tutorials/00-goatlite.md](../../../docs/tutorials/00-goatlite.md).

## Before you push

Run the gates for what you changed ([CONTRIBUTING.md, Gates](../../../CONTRIBUTING.md#gates)). Scan the pull request's title and body before you post them, with `git public-text-scan < pr-body.md`: it prints `hit on line N` for a line that names a deployment, never the name. If a name reached a public page anyway, follow [If identifying text reached a public page](../../../CONTRIBUTING.md#if-identifying-text-reached-a-public-page).

## The agent's version

The `SKILL.md` beside this file is the same capability written for an agent: the order to work in, which verb to reach for, and the exit codes.
