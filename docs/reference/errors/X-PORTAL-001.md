# X-PORTAL-001: the portal's registry database is older than the portal

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-PORTAL-001` is an error of `goat-zenoh-portal` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-PORTAL-001` or `goatbuilder explain X-PORTAL-001`.

## What it means

The portal changes no schema when it starts (ADR 1288). It read the registry database's schema version and found it older than the version this build needs, so it stopped before serving. The message names both versions.

## Why it happens

- the portal was deployed or started without the goat-zenoh-portal-store role running first
- the registry database was restored from a backup taken before the last upgrade

## What to do

One line per step or alternative:

```text
run the goat-zenoh-portal-store role for the site (the portal role runs it first on every deploy); it installs the build's schema
```

## Read more

- [`docs/adr/1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md`](../../../docs/adr/1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
