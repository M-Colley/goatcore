---
heading: For someone deploying
title: Changed: the netbird-mgmt image builds from upstream NetBird v0.85.0
---

The `netbird-mgmt` image now builds from upstream NetBird v0.85.0 (`1cbd780b`), up from
v0.71.4, with three goat patches: `skip-migrations`, `auto-peer-name` and
`service-user-token-bootstrap`. The `peer-id-bound-relay-tokens` and `setupkey-user-id-stamp`
patches are dropped. No goatnet moves with this change: the fleet pin, the stock management and
relay images and every client stay where they are until a goatnet is upgraded on the release
ladder.

What a goatnet upgraded to this image sees:

- The tables NetBird 0.83 to 0.85 add stay out of the `netbird_mgmt` repset, so peer liveness
  is per site, and a joiner adds the five new nullable columns before its seed
  ([ADR 1306](../../../docs/adr/1306-netbird-0-85-tables-stay-out-of-the-management-repset.md)).
- goatcore's SQL readers read `peer_connections` and `management_instances` where those tables
  exist, and `mgmt-host-bootstrap create-account` and the account-init play set `public_id` on
  the rows they write where the column exists.
- Clients keep authenticating to `goat-relay` with the version 1 `Auth` message, because no goat
  configuration sets management's `PeerAuth.SigningKeyFile`.
- Rollback is a pgBackRest restore
  ([upstream-upgrade-process.md](../../../docs/design/upstream-upgrade-process.md)).

(#2721)
