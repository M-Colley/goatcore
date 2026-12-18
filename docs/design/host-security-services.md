# Host security services

| Field | Value |
|---|---|
| Status | Built, not deployed: the roles and play below. No host runs them yet; each host is applied only with the host-hardening reviewer's go for that host. |
| Canon | [ADR 0800](../adr/0800-open-source-edr.md) (goat-auditd is the only source of audit rules) · [ADR 0900](../adr/0900-ubuntu-lts-luks-x86.md) (Host hardening goes through goat's own roles. Never run the stock `usg-stig` playbook or `usg fix` on goat hosts.) · [ADR 1181](../adr/1181-bringup-guarantees-operator-access.md) (operator access) |
| Code | `ops/ansible/host-security-services.yml` · `ops/ansible/roles/goat-host-journal/` · `ops/ansible/roles/goat-host-tmp/` · `ops/ansible/roles/goat-auditd/` (container engine watches) · `ops/ansible/roles/goat-host-ssh/` · `ops/ansible/roles/goat-aide/` |
| Controls | SI-7 (AIDE), AU-2 and AU-12 (audit rules), AU-11 (journal retention) |
| Related | [host-audit-and-runtime-detection.md](host-audit-and-runtime-detection.md) · [os-baseline-and-luks.md](os-baseline-and-luks.md) |

## What the play does, in order

`host-security-services.yml -e target=<one host>` runs five roles on one host per run (a target naming several hosts is refused unless `-e host_security_services_many=true`), then builds the AIDE database last, so it records the finished host.

| Step | Role | What it sets on the host |
|---|---|---|
| 1 | `goat-host-journal` | `/etc/systemd/journald.conf.d/10-persistent.conf`: `Storage=persistent`, `SystemMaxUse=2G`, `SystemKeepFree=1G`, `MaxRetentionSec=30day` (the `journald_*` variables a goatnet already sets still apply). Restarts journald when the file changes, then checks the journal writes under `/var/log/journal`. `mgmt-host-baseline.yml` writes the same file with the same bytes (below). |
| 2 | `goat-host-tmp` | `/tmp` and `/var/tmp` mounted `nodev,nosuid,noexec`, live, no reboot. A directory that is not its own mount (stock Ubuntu) becomes a bind mount of itself (`tmp.mount`, `var-tmp.mount` in `/etc/systemd/system`), so its contents stay visible. A directory that is already a mount gets a drop-in with its current options plus these three, then a remount. The role owns these three flags: one taken out of `goat_host_tmp_options` is cleared, also on a mount whose fstab line or unit set it. apt is pointed at `/var/lib/goat-apt-tmp` for debconf config scripts (`APT::ExtractTemplates::TempDir`), which it would otherwise run from `/tmp`. |
| 3 | `goat-auditd` | The existing STIG rule set, plus the container engine (below). |
| 4 | `goat-host-ssh` | Sets `X11Forwarding no`, `PermitEmptyPasswords no` and `PermitUserEnvironment no` in `/etc/ssh/sshd_config.d/00-goat-host.conf`. |
| 5 | `goat-aide` | Installs AIDE, writes `/etc/aide/aide.conf.d/99_goat` (audit tools and excludes, below), checks the configuration parses, writes the daily check (`/usr/local/sbin/goat-aide-check`, `goat-aide-check.service`, `goat-aide-check.timer`) and turns Ubuntu's `dailyaidecheck.timer` off. |
| last | `goat-aide` `init` | `aideinit` when there is no database. An existing database is kept unless `-e goat_aide_reinit=true`: a rebuild after an unreviewed change would record that change as the reference. Then `goat-aide-check.timer` is turned on, only if the database exists: a run that stops earlier leaves the check off instead of failing daily on a missing database. After a build it also starts `goat-aide-check.service` once, in the background, so the result and its alerts match the new database within minutes rather than at the next daily run. |

## The journal file written by two plays

`mgmt-host-baseline.yml` (its F-231 tasks) and `goat-host-journal` both write `/etc/systemd/journald.conf.d/10-persistent.conf`. They write the same bytes, for the defaults and for a goatnet's `journald_*` values, so on a host that runs both, neither one changes the file the other wrote, and journald is not restarted by each in turn. `roles/goat-host-journal/tests/test_same_as_baseline.py` renders both and fails on any difference.

Owed: `mgmt-host-baseline.yml` calls `goat-host-journal` in place of its own F-231 tasks. This is a separate change, made when that play is next open for changes. Designed, not built.

## Container engine audit rules (goat-auditd)

One list for Docker and Podman; a path the host does not have is left out when the rules are rendered. The rules are off in goat-auditd by default (`goat_auditd_container_rules: false`); only `host-security-services.yml` turns them on, for the one host it runs on, so `goat-auditd-deploy.yml` alone renders none of them. On a host `host-security-services.yml` has set up, a later `goat-auditd-deploy.yml` run removes them unless the host's host_vars set `goat_auditd_container_rules: true`.

| Key | Rule | Paths |
|---|---|---|
| `container_engine` | `-w <path> -p wa` | `dockerd`, `docker`, `docker-proxy`, `containerd`, `containerd-shim-runc-v2`, `runc`, Docker CLI plugins, `podman`, `conmon`, `crun`, `/usr/lib/podman` |
| `container_config` | `-w <path> -p wa` | `/etc/docker`, `/etc/default/docker`, `/etc/containerd`, `/etc/containers`, the engine's systemd units and sockets, their `.service.d` drop-in directories |
| `container_cli` | exec by a logged-in person (`auid>=1000`) | `/usr/bin/docker`, `/usr/bin/podman` |
| `container_storage` | `-a always,exit -F path=<root> -F perm=wa` | `/var/lib/docker`, `/var/lib/containerd`, `/var/lib/containers/storage`, and the `data-root` in `/etc/docker/daemon.json` when it names one |

A storage root is a path rule on the directory itself, not a `-w` watch: a `-w` watch on a directory is recursive and would record every write a container makes.

## OpenSSH

The play uses GOAT roles and keeps the existing authentication methods, keys and crypto settings. It leaves the initramfs unlock service alone. Check mode previews the drop-in. On apply, the role runs `sshd -t` and checks that the daemon reads the file and reports all three settings as `no` with `sshd -T`. For `sshd -T -C`, the role reads the SSH connection addresses before sudo. With other transports it checks the operator name alone. These checks cover the default Ubuntu service configuration, the global settings and the operator context. Other accounts, source addresses, host names or custom daemon options require separate verification.

After validation the role reloads `ssh.service` when it installs the fragment or the reload record is missing or stale. On SSH connections, Ansible must open a fresh operator login after the reload before it records success. With native OpenSSH multiplexing, the probe bypasses the existing control socket and leaves it available for recovery. Without multiplexing or with Paramiko, a refused login can also prevent rollback. Set `ansible_ssh_extra_args` in inventory or the Ansible configuration. The role rejects an extra variable that overrides its socket options. Other transports cannot verify SSH access. Test a new operator login separately in that case.

Before replacing the fragment, the role saves its contents and mode or records its absence in `/etc/ssh/.goat-host-ssh.pending`. This root-only file sits outside the drop-in directory. After an interruption, a retry uses the same original state even if the new file already has the desired contents. The role refuses to overwrite an unexpected replacement. Inspect the fragment and rollback record before retrying in that case. A retry that stops before validation leaves the new fragment in place. Before restarting `ssh.service`, check it with `sshd -t` or restore the prior state saved in the rollback record.

The record in `/run/goat-host-ssh.reloaded` tracks the device, inode and change time of `sshd_config`, the `sshd_config.d` directory and its `*.conf` files. The role takes this snapshot before validation and compares it again after validation and after reload. A detected edit stops the play. A change during reload leaves the previous receipt in place for a retry. Only the version checked before reload can be recorded, so a later edit still requires another reload. Keep other writers idle during the play. The first apply after reboot reloads the service. Custom include paths require separate verification.

If validation, reload or the fresh login fails with an install pending, the role tries to restore the prior file or remove a first install. If it attempted a reload, it also tries to reload the restored configuration. A separate file can still block access. Keep the current session open, inspect the other SSH files and verify a fresh login before disconnecting. If the connection is lost, recovery may require console access. Verify each affected access path before recording host compliance.

## AIDE

Watched with `p+i+n+u+g+s+b+acl+xattrs+sha512`, as the STIG asks for the audit tools: `auditctl`, `auditd`, `ausearch`, `aureport`, `autrace`, `augenrules`. The rest of the host follows Ubuntu's AIDE rules.

Not watched, because their contents change by design (`goat_aide_excludes`; a goatnet adds its own in `goat_aide_excludes_extra`):

| Path | What is there |
|---|---|
| `/var/lib/docker`, `/var/lib/containerd`, `/var/lib/containers`, Docker's `data-root` | Container engine storage |
| `/opt/docker-data` | Each service's data (observability, minio, goat-logship buffers) |
| `/var/log` | Logs, the journal and the audit log (goat-auditd records changes to the audit configuration) |
| `/var/lib/node_exporter/textfile` | Metrics rewritten every minute |
| `/tmp`, `/var/tmp` | Temporary files |

Configuration stays watched, including each service's compose directory under `/opt/<service>`.

### The daily check and its alerts

`goat-aide-check.timer` runs `aide --check` once a day at 03:30 plus up to an hour. The report goes to the journal (`journalctl -u goat-aide-check`); the result goes to the node-exporter textfile collector as `goat_aide.prom`:

| Metric | Value |
|---|---|
| `goat_aide_database_present` | 1 when `/var/lib/aide/aide.db` exists |
| `goat_aide_check_exit_code` | 0 no change; 1 to 7 files added, removed or changed; 14 and up an AIDE error; 255 not run, no database |
| `goat_aide_check_last_run_timestamp_seconds` | When the check last finished |

goat-obs `ops/compose/goat-obs/prometheus/rules/host-integrity.yml` alerts on it, all `severity: warning`:

| Alert | Fires when |
|---|---|
| `HostIntegrityChanged` | Exit code 1 to 7. Each change is matched to a package update or deploy; once all are, the database is rebuilt with `-e goat_aide_reinit=true`. |
| `HostIntegrityCheckFailed` | Exit code 14 and up, or no database |
| `HostIntegrityCheckStale` | No result for 30 hours: the timer stopped |

A result stays until the next check replaces it, so an alert stays firing until the host is clean or the database is rebuilt. Ubuntu's `dailyaidecheck.timer` is turned off: its result reaches only the journal and mail, and by default it writes `aide.db.new` every night.

## Per host

1. `--check --diff` run, its output to the host-hardening reviewer with the two lists above.
2. The reviewer's go for the host.
3. Apply; then goat's health checks; then the after-scan.

Hosts go one at a time: the observability pair first, then core hosts, the break-glass host last; a development goatnet before a production one.

## Decided by the host-hardening reviewer

The AIDE exclude list, the container audit watch list, whether SSSD is enabled on goat hosts (no goat role configures it; this play does not), and the go for each host.
