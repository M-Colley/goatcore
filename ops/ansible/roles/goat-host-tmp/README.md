# goat-host-tmp

Part of the host security services: [host-security-services.md](../../../../docs/design/host-security-services.md). Run through `ops/ansible/host-security-services.yml`, one host per run. Tests: `tests/syntax-check.sh` (syntax check of the play, then `tests/render.yml`).

The role owns the `nodev`, `nosuid` and `noexec` flags on `/tmp` and `/var/tmp`, including on a mount from fstab or systemd: one left out of `goat_host_tmp_options` is cleared (`dev`, `suid` or `exec`), even if the mount's own unit or fstab line set it.
