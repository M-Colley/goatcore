# E_PASSKEY_NEEDS_PASSWORD: goat admin onboard was asked for a passkey without a password

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `E_PASSKEY_NEEDS_PASSWORD` is printed by `goat`. The same text offline: `goat explain E_PASSKEY_NEEDS_PASSWORD` or `goatbuilder explain E_PASSKEY_NEEDS_PASSWORD`.

## What it means

The onboarding manifest's ory_site.credentials asks for a passkey with password: false on a goatnet that does not sign in with passkeys alone (goat admin onboard), or for any passkey (operator-onboard.yml's enroll leg). Neither mints a recovery code: only the id console does, where every mint is recorded and approved (ADR 1319 decision 11). Without passkey-only sign-in a person given only a passkey would have no way to sign in the first time, so the command stopped before creating anything.

## Why it happens

- the candidate or sponsor chose a passkey and turned the password off in the onboarding request
- a hand-written manifest sets ory_site.credentials.password: false beside passkey: true
- the goatnet signs in with passkeys alone, but this context has no ory_kratos_passwordless key, or the goatnet's group_vars do not set it

## What to do

One line per step or alternative:

```text
set ory_site.credentials.password: true as well and run goat admin onboard again; the person signs in with the password and adds the passkey on the settings page after the first sign-in
on a goatnet that signs in with passkeys alone, run goat context refresh so the context carries ory_kratos_passwordless; if it is still missing, set ory_kratos_passwordless in the goatnet's group_vars and redeploy goat-get
for operator-onboard.yml's enroll leg, set passkey: false and password: true
```

## Read more

- [`docs/design/onboard-rotate-revoke-streamlining.md`](../../../docs/design/onboard-rotate-revoke-streamlining.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat` exits with 2.
