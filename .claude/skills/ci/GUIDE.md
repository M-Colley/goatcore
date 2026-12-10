# ci — human guide

> The human doorway to the `ci` skill. It points at the canonical source and does not restate it.

## When you're here

You are about to push a change to goatcore, or a pull request of yours is red.

## Where the real instructions live

- [CONTRIBUTING.md, "Gates"](../../../CONTRIBUTING.md#gates): the one command, `ops/ci/local-gates.sh`, its flags (`--list`, `--only`, `--fast`, `--queue`), documents-only pull requests, the merge queue, reading a red result job, and the polling budget.
- `ops/ci/local-gates.sh --help`: the flags, from the script.
- [docs/design/ci-discipline.md](../../../docs/design/ci-discipline.md): how the selection is made and what is built.

## The short form

1. `git fetch origin main`, then `ops/ci/local-gates.sh --list` to see what CI will run for your change.
2. `ops/ci/local-gates.sh` and push only when it exits 0.
3. Red twice in a row: stop pushing, run it on the exact head, fix everything it lists, push once.

## The agent's version

The `SKILL.md` beside this file is the same procedure written for an agent, with the report it owes in the pull request.
