# X-EDR-001: goat-edr refused its configuration, so it read no sensor file

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-EDR-001` is an error of `goat-edr` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-EDR-001` or `goatbuilder explain X-EDR-001`.

## What it means

goat-edr run reads one JSON configuration file (--config): the host's id, site, peer and mesh address, and for each sensor its name, version and the absolute path of the file it writes. A value was missing, empty or of the wrong shape, or the file could not be read, and goat-edr stopped before reading any sensor file. The message names the value. Nothing about a deployment has a default.

## Why it happens

- the configuration file is missing or unreadable by the goat-edr user
- a host value (id, site, peer, mesh_address) is empty, or host.kernel is unset where /proc/sys/kernel/osrelease cannot be read
- the sensors list is empty, names a sensor twice, gives a relative path or an empty version, or names goat-sensor, which has no adapter yet
- the file holds a field goat-edr does not know, or is not JSON

## What to do

One line per step or alternative:

```text
correct the value the message names in the configuration file, then start goat-edr again
check the file parses: python3 -m json.tool <config file>
```

## Read more

- [`docs/design/endpoint-detection.md`](../../../docs/design/endpoint-detection.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat-edr` exits with 2.
