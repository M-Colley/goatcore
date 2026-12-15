# X-EDR-002: goat-edr-sensor refused its configuration, so it loaded nothing into the kernel

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-EDR-002` is an error of `goat-edr-sensor` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-EDR-002` or `goatbuilder explain X-EDR-002`.

## What it means

goat-edr-sensor run reads one JSON configuration file (--config): the eBPF object to load, the SPIFFE map file, the output file, the metrics directory, the cgroup v2 mount and the watched paths. A value was missing, relative or of the wrong shape, the file could not be read, or the SPIFFE map file was refused, and goat-edr-sensor stopped before loading any program. The message names the value. Only output (/var/log/goat-edr-sensor/records.jsonl) and cgroup_root (/sys/fs/cgroup) have defaults; nothing about a deployment does.

## Why it happens

- the configuration file is missing or unreadable by root
- ebpf_object or spiffe_map is missing, or a path (ebpf_object, output, metrics_dir, cgroup_root, spiffe_map, a watched path) is not absolute
- the SPIFFE map file is missing, is not JSON, names the cgroup root, or holds a value that is not a SPIFFE ID or is longer than the kernel map holds (254 bytes)
- the file holds a field goat-edr-sensor does not know, or is not JSON
- cgroup_root does not exist or is not on a cgroup v2 file system (a cgroup v1 or hybrid mount, or a plain directory)

## What to do

One line per step or alternative:

```text
correct the value the message names, then start goat-edr-sensor again
check each file parses: python3 -m json.tool <file>
point cgroup_root at the cgroup v2 mount: stat -f -c %T <path> prints cgroup2fs
```

## Read more

- [`docs/design/endpoint-detection.md`](../../../docs/design/endpoint-detection.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat-edr-sensor` exits with 2.
