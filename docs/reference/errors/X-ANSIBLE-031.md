# X-ANSIBLE-031: a proxy's sign-in lifetime is over 60 minutes, so the role did not deploy it

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-ANSIBLE-031` is an error of `ansible` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-ANSIBLE-031` or `goatbuilder explain X-ANSIBLE-031`.

## What it means

Each web surface sits behind an oauth2-proxy sidecar that reads a person's groups once, at sign-in, and keeps them in its own cookie; nothing re-reads them, and ending the person's Kratos sessions does not end that cookie. The cookie's lifetime is therefore how long a person removed from a group keeps the access. The role that deploys the sidecar read its lifetime variable, named in the message, and found a value that is not whole minutes from 1m to 60m. It stopped before rendering anything; the running sidecar keeps the lifetime it had.

## Why it happens

- the goatnet's group_vars set the variable to a longer lifetime, such as 8h, or to a form other than whole minutes, such as 1h or 3600s
- group_vars written for an earlier release, when the lifetime of oauth2-proxy-surface was 8h

## What to do

One line per step or alternative:

```text
set the variable the message names to whole minutes, 60m at most, in the goatnet's group_vars, or remove the setting to take the role's default
run the role's playbook again
```

## Read more

- [`docs/design/identity-access-and-onboarding-reference.md`](../../../docs/design/identity-access-and-onboarding-reference.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
