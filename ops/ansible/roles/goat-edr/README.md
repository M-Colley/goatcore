# goat-edr

Runs `goat-edr` on a Linux host ([endpoint-detection.md](../../../../docs/design/endpoint-detection.md), ADR 1338). goat-edr reads each sensor's output file, writes goat events (goat.edr.event/v1) to `/var/log/goat-edr/events.jsonl` for goat-logship's `edr:goat` source, and writes `goat_edr.prom` to the node-exporter textfile directory. goat-obs pages `EdrAdapterStalled` when that file stops changing.

```bash
ansible-playbook -i <inventory> ops/ansible/goat-edr-deploy.yml -e target=<group> --check --diff
```

## What it needs

| Input | Where it comes from |
|---|---|
| `goat_edr_version`, `goat_edr_sha256.<arch>` | A goatcore release `goat-edr/v<version>` and the digests of `goat-edr-linux-amd64` and `goat-edr-linux-arm64` in its signed `SHA256SUMS` (the release's notes give the cosign check to run first). The role stops while either is empty |
| `/etc/goat-edr/sensors.d/*.json` | One file per sensor, written by the sensor roles: `{"name", "version", "path"}`. The role stops on a host with none |
| peer and mesh address | `netbird status --json` on the host, or `goat_edr_peer` and `goat_edr_mesh_address` |
| `site_id` | The goatnet's group_vars |

## What it changes on the host

| Path | What |
|---|---|
| `/usr/local/bin/goat-edr` | The pinned binary, checked by digest and by `--version` |
| `/etc/goat-edr/config.json` | goat-edr's configuration |
| `/etc/systemd/system/goat-edr.service` | Runs as root with no capabilities and no network. Writes only the state directory, the event file's directory and the textfile directory |
| `/var/lib/goat-edr/` | Each sensor's file offsets, so a restart resumes where it stopped |
| `/var/log/goat-edr/` | Setgid to `goat_edr_log_group` (default `adm`). The event file is `0640`, so goat-logship can read it by that group |
| `/etc/logrotate.d/goat-edr` | Rotates the event file daily, keeps `goat_edr_output_rotate_days`, and recreates it `0640` |

A change to the binary, the configuration or the unit restarts goat-edr.

## Roll back

Turn goat-logship's `logship_source_goat_edr` off, then run `systemctl disable --now goat-edr`. The sensors keep running.
