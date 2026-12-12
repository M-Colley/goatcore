# X-ANSIBLE-008: otel-collector has no OpenObserve endpoint to forward to

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-ANSIBLE-008` is an error of `ansible` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-ANSIBLE-008` or `goatbuilder explain X-ANSIBLE-008`.

## What it means

The otel-collector role forwards OTLP to OpenObserve at otel_openobserve_endpoint, and the variable has no default: where OpenObserve answers belongs to the deployment. goatstuff's openobserve role publishes it on the obs host's site LAN address and loopback only, never on Docker's bridge, so the collector's container reaches it at that LAN address. The role stopped before changing anything because the variable is unset or is not an http(s) URL.

## Why it happens

- otel_openobserve_endpoint is not set in the obs host's group_vars or host_vars
- a value from a build before this check, http://host.docker.internal:5080/api/default, which OpenObserve no longer answers on

## What to do

One line per step or alternative:

```text
set otel_openobserve_endpoint: "http://<the obs host's site LAN address>:5080/api/default" for the obs host, the address goatstuff's openobserve role takes as openobserve_listen_addr, and run the role again
```

## Read more

- [`docs/design/observability-wide-events.md`](../../../docs/design/observability-wide-events.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
