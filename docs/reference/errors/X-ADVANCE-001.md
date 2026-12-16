# X-ADVANCE-001: security-notice grants lack valid deployment configuration

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-ADVANCE-001` is an error of `goat-id-console` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-ADVANCE-001` or `goatbuilder explain X-ADVANCE-001`.

## What it means

Security-notice grants use one configured private repository and its restricted token on the hub or single-site console.

## Why it happens

- SECURITY_ADVANCE_REPO is not one owner/repository
- only one of SECURITY_ADVANCE_REPO and GITHUB_SECURITY_ADVANCE_TOKEN is set on the hub
- GITHUB_SECURITY_ADVANCE_TOKEN is set on a spoke

## What to do

One line per step or alternative:

```text
set both values on the hub or single-site console, using a token restricted to that repository in GitHub
leave both values empty to disable optional security-notice grants
remove GITHUB_SECURITY_ADVANCE_TOKEN from the spoke configuration
```

## Read more

- [`docs/design/identity-lifecycle-github-boundary.md`](../../../docs/design/identity-lifecycle-github-boundary.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat-id-console` exits with 1.
