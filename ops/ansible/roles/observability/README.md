# observability role

Deploys the Phase 2 observability MVP onto an mgmt-host: Prometheus +
Alertmanager + node-exporter + postgres-exporter, scraping local services
and the peer mgmt-host across the Netbird mesh.

Composes on top of the existing mgmt-host base stack (`docker-compose.yml`)
via `docker-compose.obs.yml` — no changes to the base file.

## Variables

Required per-host (set in inventory):

| Var | Example | Meaning |
|---|---|---|
| `site_name` | `<site>-a` | Prometheus `external_labels.site` |
| `peer_node_exporter_target` | `<peer mesh IP>:9100` | peer mgmt-host mesh IP + node-exporter port |
| `peer_signal_metrics_target` | `<peer mesh IP>:9090` | peer mgmt-host mesh IP + signal-server /metrics port |

Required at play invocation time (from env / 1Password):

| Var | Meaning |
|---|---|
| `postgres_superuser_password` | needed to bootstrap the `monitoring` PG role |
| `postgres_exporter_password` | password granted to the `monitoring` role |

Defaults (overridable):

| Var | Default | Meaning |
|---|---|---|
| `postgres_exporter_db_tls` | `false` | true: postgres-exporter connects to postgres-a with `sslmode=verify-full` and the `monitoring` SPIFFE certificate (`POSTGRES_EXPORTER_DB_SSL` in `.env`), which `postgres-exporter-spiffe-helper` (profile `postgres-exporter-tls`) writes into `/opt/docker-data/postgres-exporter-svid`; false removes the helper, its config and the files. Must be a boolean. `ops/ansible/obs.yml` reads the same switch for the goat-obs exporter (design row 5 of `docs/design/validated-encryption-every-hop.md`) |
| `postgres_exporter_uid` | `65534` | the exporter image's user, which owns the SVID directory and runs the helper |
| `postgres_exporter_spire_socket_dir` | `/run/spire/sockets` | the SPIRE agent's socket directory; the switch is refused when `agent.sock` is not there |
| `mgmt_postgres_exporter_spiffe_helper_memory`, `mgmt_postgres_exporter_spiffe_helper_memory_reservation` | unset (`64M`, `16M`) | the helper's memory limit and reservation, written to `.env` by `mgmt-host.yml` |

## Idempotency

- PG role creation uses `CREATE ROLE IF NOT EXISTS`.
- Password reset runs every play (rotation = re-run).
- Compose pull + up are declarative; Docker skips no-op cases.

## Source of truth

Alert rules / prometheus.yml / alertmanager.yml live in
`ops/compose/mgmt-host/monitoring/` and are copied verbatim by this role.
The `ops/monitoring/` tree is the original skeleton and should stay in
sync — when you update rules here, mirror them there.
