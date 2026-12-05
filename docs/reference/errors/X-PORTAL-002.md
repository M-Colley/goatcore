# X-PORTAL-002: another site owns this record, so this site's portal refused the change

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-PORTAL-002` is an error of `goat-zenoh-portal` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-PORTAL-002` or `goatbuilder explain X-PORTAL-002`.

## What it means

The portal answered HTTP 409 not_owner_site: the record (an org's name, sponsorship or labels, a topic budget, a probation hold, an access request, a slot, a carriage pod and its generation number) belongs to another site of the goatnet, and only that site changes it, so two sites never write it while cut off from each other. The message names the owning site. Nothing was changed.

## Why it happens

- the change was asked at a site that did not make the record
- a record made before the goatnet had more than one site belongs to the hub, and the change was asked at another site

## What to do

One line per step or alternative:

```text
make the change through the portal of the site the message names; while that site is cut off, the change waits until the link returns
```

## Read more

- [`docs/design/island-mode-multi-writer.md`](../../../docs/design/island-mode-multi-writer.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
