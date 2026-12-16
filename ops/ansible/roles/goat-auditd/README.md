# goat-auditd

auditd with the audit rules of the DISA Ubuntu STIG, on every host ([ADR 0800](../../../../docs/adr/0800-open-source-edr.md)). Design and status: [host-audit-and-runtime-detection.md](../../../../docs/design/host-audit-and-runtime-detection.md).

## What it does

1. Measures the kernel (`ops/ansible/tasks/host-detection-capability.yml`): syscall auditing and BTF, written for node-exporter as `goat_host_audit` and `goat_host_btf`. A kernel without syscall auditing gets a SKIP line and nothing else.
2. Installs auditd, enables it at boot and starts it.
3. Reads the host's syscall table (`ausyscall b64 --dump`, and `b32` on x86_64) and renders `/etc/audit/rules.d/30-goat-stig.rules` with only the names that architecture has. Watched and privileged paths that do not exist on the host are left out.
4. Loads the rules with `augenrules --load` and counts what the kernel holds. On a refused line or a short count it puts the previous rule file back, reloads it, and stops naming the line auditctl refused, so a refused set never stays half loaded. The rule file carries `-D`, so a load replaces the kernel's rules; the rescue runs `auditctl -D` before its reload, so a previous file without `-D` also replaces them. The stop message says the previous set is back only when the kernel holds as many rules as `/etc/audit/audit.rules`. With the running set locked (`enabled 2`) it writes the file for the next boot and does not load it.
5. Installs `goat-auditd-health.timer`, which writes `goat_auditd.prom` for the node-exporter textfile collector every minute. `ops/compose/goat-obs/prometheus/rules/host-audit.yml` alerts on it.

goat-logship's auditd source already reads `/var/log/audit/audit.log`, so the events reach the existing pipeline wherever goat-logship runs.

## Variables

| Variable | Default | What it is |
|---|---|---|
| `goat_auditd_immutable` | `false` | Lock the rule set until reboot (`-e 2`), as the STIG asks. With it on, a rule change takes effect only after a reboot. |
| `goat_auditd_min_auid` | `1000` | Lowest login uid the file and system call rules record. |
| `goat_auditd_backlog_limit` | `8192` | Kernel audit backlog. Raise it when `HostAuditEventsLost` fires. |
| `goat_auditd_textfile_dir` | `node_exporter_textfile_host_dir`, else `/var/lib/node_exporter/textfile` | Where this host's node-exporter reads textfiles. |
| `goat_auditd_watches`, `goat_auditd_privileged_commands`, `goat_auditd_syscall_rules` | the STIG set | The rules. |

## Test

```bash
ansible-playbook ops/ansible/roles/goat-auditd/tests/render.yml
ansible-playbook ops/ansible/roles/goat-auditd/tests/capability.yml
```

It renders the rule set from the syscall tables in `tests/` (x86_64 b64 and b32, aarch64 b64) and fails if a rendered rule names a syscall the table lacks, if a missing path is rendered, or if the rule count the health metric reports differs from the file.

## Roll back

Delete `/etc/audit/rules.d/30-goat-stig.rules` and `/etc/audit/rules.d/99-goat-finalize.rules`, run `auditctl -D` and then `augenrules --load` (after a reboot if the set was locked; the deleted rule file carried the `-D` that clears the kernel's rules), and stop and disable `goat-auditd-health.timer`.

## Container engine

`goat_auditd_container_rules` (default `false`; `host-security-services.yml` sets it `true`) turns on the rules that `goat_auditd_container_watches`, `goat_auditd_container_commands` and `goat_auditd_container_storage` add for the container engine's binaries, configuration and storage roots, for Docker and Podman alike; a path the host lacks is left out. The Docker `data-root` in `/etc/docker/daemon.json` is added as a storage root. Each storage root is a path rule on the directory itself, never a recursive `-w` watch. On a host that `host-security-services.yml` has set up, `goat-auditd-deploy.yml` run on its own renders the default and removes those rules; that host keeps them with `goat_auditd_container_rules: true` in its host_vars. List and keys: [host-security-services.md](../../../../docs/design/host-security-services.md#container-engine-audit-rules-goat-auditd).
