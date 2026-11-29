# X-NETBIRD-003: a service-identity token does not authenticate to NetBird management

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-NETBIRD-003` is an error of `netbird` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-NETBIRD-003` or `goatbuilder explain X-NETBIRD-003`.

## What it means

netbird-service-identities.py --live (also standup phase 12, si-mint) sent a service identity's stored token to the goatnet's NetBird management API, and the API answered 401, 403 or 404 instead of 200. NetBird management answers 404 for a token it does not know, so the 404 comes from NetBird, not from GitHub.

## Why it happens

- the goatnet's control plane was torn down and stood up again, or rebuilt, so the stored token belongs to no account there
- the token was deleted or has expired in the NetBird dashboard
- the store holds a wrong copy of the token

## What to do

One line per step or alternative:

```text
ops/scripts/netbird-service-identities.py <goatnet> --live (lists each identity and its state)
ops/scripts/netbird-service-identities.py <goatnet> --mint (mints a new token where the service user holds none on this control plane)
```

## Read more

- [`docs/design/netbird-service-identities.md`](../../../docs/design/netbird-service-identities.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
