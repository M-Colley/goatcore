# X-ANSIBLE-007: spire-server did not report healthy, so the spire role left spire-agent as it was

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-ANSIBLE-007` is an error of `ansible` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-ANSIBLE-007` or `goatbuilder explain X-ANSIBLE-007`.

## What it means

The spire role brought spire-server up and read the health Docker records for it (docker inspect) a bounded number of times (spire_server_health_retries + 1 checks, spire_server_health_delay_s seconds apart); Docker never recorded it as healthy. The role reads Docker's recorded status, not a fresh healthcheck, because spire-agent's depends_on gates on it, and it lags a recovered server by up to one healthcheck interval (30 s). The role stopped before the step that brings spire-agent up with the server: that step, run while the server is not healthy, would replace a running agent with one that never starts. The agent keeps serving the SVIDs it holds; if the server was recreated or restarted it is cut off from it, and ContainerNetnsDetached fires where goat-obs runs on the mgmt host.

## Why it happens

- spire-server cannot reach its datastore (postgres-a down, or a wrong SPIRE_DB_PASSWORD in .env.spire)
- a server.conf the server cannot load, after a change to the spire role's settings
- the host is slow to start the server and the checks ran out; spire_server_health_retries or spire_server_health_delay_s is too small for it

## What to do

One line per step or alternative:

```text
read why the server is not healthy: docker logs --tail 50 spire-server
once docker inspect -f '{{.State.Health.Status}}' spire-server reports healthy, run the spire role again
```

## Read more

- [`docs/design/spire-agent-server-link.md`](../../../docs/design/spire-agent-server-link.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
