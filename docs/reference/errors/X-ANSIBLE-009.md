# X-ANSIBLE-009: obs-log-receiver has no OpenObserve address to write to

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-ANSIBLE-009` is an error of `ansible` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-ANSIBLE-009` or `goatbuilder explain X-ANSIBLE-009`.

## What it means

The obs-log-receiver role writes the site's logs to OpenObserve at obs_log_receiver_openobserve_url, and the variable has no default: where OpenObserve answers belongs to the deployment. goatstuff's openobserve role publishes it on the obs host's site LAN address and loopback only, never on Docker's bridge, so the receiver's container reaches it at that LAN address. The role stopped before changing anything because the variable is unset or is not an http(s) URL with no path.

## Why it happens

- the role was run on its own, not through goatstuff's obs-openobserve-deploy.yml, which sets the variable
- a value from a build before this check, http://host.docker.internal:5080, which OpenObserve no longer answers on

## What to do

One line per step or alternative:

```text
run goatstuff's obs-openobserve-deploy.yml, which passes the receiver OpenObserve's address, port and account
or set obs_log_receiver_openobserve_url: "http://<the obs host's site LAN address>:5080" for the obs host and run obs-log-receiver.yml again
```

## Read more

- [`ops/ansible/roles/obs-log-receiver/README.md`](../../../ops/ansible/roles/obs-log-receiver/README.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
