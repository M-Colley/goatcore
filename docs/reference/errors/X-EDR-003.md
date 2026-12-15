# X-EDR-003: the kernel refused goat-edr-sensor's programs or maps, so no records are written

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-EDR-003` is an error of `goat-edr-sensor` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-EDR-003` or `goatbuilder explain X-EDR-003`.

## What it means

goat-edr-sensor reads the running kernel's BTF (/sys/kernel/btf/vmlinux) to find the struct members its programs read, loads its eBPF object, pins its maps under /sys/fs/bpf/goat and attaches two tracepoints (sched_process_exec, sched_process_exit), an fentry (security_file_open) and two fexits (tcp_connect, inet_csk_accept). One of these steps failed and goat-edr-sensor stopped. The message names the kernel release and the step.

## Why it happens

- goat-edr-sensor is not running as root, or lacks CAP_BPF, CAP_PERFMON and CAP_SYS_RESOURCE
- the kernel has no BTF (CONFIG_DEBUG_INFO_BTF), or lacks a struct member or function the programs need; the message names it
- bpffs is not mounted on /sys/fs/bpf, so the maps cannot be pinned
- the verifier refused a program: the eBPF object was built for another version of goat-edr-sensor

## What to do

One line per step or alternative:

```text
run goat-edr-sensor as root, then start it again
mount bpffs: mount -t bpf bpf /sys/fs/bpf
on a kernel without BTF (the no-btf tier), run auditd and osquery: goat-edr reads them without goat-edr-sensor, and Falco's modern probe needs BTF too
on a kernel with BTF that lacks the named member or function, run Falco, auditd and osquery: goat-edr reads them without goat-edr-sensor
install the eBPF object from the same build as the goat-edr-sensor binary
```

## Read more

- [`docs/design/endpoint-detection.md`](../../../docs/design/endpoint-detection.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)

## Exit code

`goat-edr-sensor` exits with 1.
