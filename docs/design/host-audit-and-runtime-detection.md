# Host audit and runtime detection

| Field | Value |
|---|---|
| Status | Built: auditd with the DISA Ubuntu STIG audit rules on every host, its health metrics and alert rules. Designed, not built: runtime detection of process, file and network behaviour on a host; host state queries. |
| Canon | [ADR 0800](../adr/0800-open-source-edr.md) |
| Code | `ops/ansible/roles/goat-auditd/` · `ops/ansible/goat-auditd-deploy.yml` · `ops/compose/goat-obs/prometheus/rules/host-audit.yml` · the auditd source in `ops/ansible/roles/goat-logship/templates/vector.yaml.j2` |
| Related | [host-security-services.md](host-security-services.md) (container engine audit rules, AIDE, journal, /tmp) · [deception-layer.md](deception-layer.md) (decoys page on first touch) · [os-baseline-and-luks.md](os-baseline-and-luks.md) (the `usg-stig` role) · [threat model, section `host`](../security/threat-model.md#host-operating-system) |

## What it is

ADR 0800 names three layers of host detection: a record of system calls (auditd), runtime behaviour rules (Falco in the ADR), and host state queries (osquery in the ADR). This document tracks what exists of each.

The record of system calls is built. Every host a goatnet deploys `goat-auditd` to runs auditd with the audit rules of the DISA Ubuntu STIG. The events land in `/var/log/audit/audit.log`. goat-logship already reads that file (`logship_source_auditd`), normalizes each line to OCSF and ships it off the host, so the new rules reach the existing pipeline without a change to goat-logship.

## Parts and status

| Part | What it does | Status |
|---|---|---|
| auditd on every host | `goat-auditd` installs auditd, enables it at boot and starts it | Built |
| STIG audit rules | File watches on identity, privilege and login records; each run of a privileged command by a logged-in person; privileged execution (`execve` where the effective user is root and the real user is not); permission, ownership, attribute, deletion, module and mount system calls by a logged-in person; failed opens (EPERM, EACCES) | Built |
| Rules match the kernel | The role reads the host's syscall table (`ausyscall <arch> --dump`) and drops every name the architecture lacks; a rule with none left is dropped. auditctl stops loading a file at the first unknown name, so without this one bad line would leave every later rule out. | Built; `ops/ansible/roles/goat-auditd/tests/render.yml` renders for x86_64 (b64 and b32) and aarch64 |
| Load is proved, or undone | After `augenrules --load` the play counts the rules the kernel holds by key. auditctl keeps the lines before the first one it refuses, so a refused line in any rules file, or a short count, makes the play put the previous rule file and lock file back, reload them, and stop with the line auditctl refused: a refused set never stays half loaded, and a lock written in the failed run never locks the previous rules. The rule file carries `-D`, so a load replaces the kernel's rules, and the rescue runs `auditctl -D` before its reload, so a previous file without `-D` also replaces them; the play says the previous set is back only when the kernel holds as many rules as `/etc/audit/audit.rules`, the file the reload built. With the running set locked (`enabled 2`) the play writes the file, says it loads at the next boot, and does not load it | Built |
| Kernel capability measured | Before anything is installed, the role reads whether the kernel audits system calls and whether its BTF is readable (`ops/ansible/tasks/host-detection-capability.yml`). A kernel without syscall auditing gets no rules and a SKIP line; both facts go to node-exporter as `goat_host_audit` and `goat_host_btf`. Tiers: [endpoint-detection.md](endpoint-detection.md#capability-tiers) | Built |
| Rule set locked until reboot (`-e 2`) | Asked for by the STIG | Built, off by default (`goat_auditd_immutable`): with the lock on, a rule change takes effect only after a reboot |
| Health metrics | `goat-auditd-health.timer` writes `goat_auditd_up`, `goat_auditd_enabled`, `goat_auditd_stig_rules_loaded`, `goat_auditd_stig_rules_expected`, `goat_auditd_lost_total` and `goat_auditd_backlog` to the node-exporter textfile directory every minute | Built |
| Alerts | `HostAuditDown` (critical), `HostAuditRulesMissing`, `HostAuditEventsLost`, `HostAuditReportStale` (warning), routed by severity like every other rule | Built; `ops/compose/goat-obs/prometheus/tests/host-audit.test.yml` |
| Events off the host | goat-logship's auditd source; STIG events classify as `auth:privesc`, config watches as `config:change` | Built in goat-logship. Reaches a host only where goat-logship runs there |
| Runtime behaviour rules | A shell spawned in a container, a read of a sensitive file, an unexpected outbound connection, recorded and alerted as they happen | Designed, not built. The tool is under review; goat-logship's `runtime:falco` source is ready and off |
| Host state queries | Inventory and drift queries across hosts | Not built. goat-logship's `host:drift` source is ready and off |

## What the rules do and do not record

The file and system call rules record only a logged-in person (login uid 1000 or above, and set). Services and containers have no login uid, so their ordinary file activity is not recorded and does not flood the log. Privileged execution and the identity and privilege file watches record every actor.

An intruder who gains root can stop auditd or delete the rules. The durable evidence of that is in the audit record itself: auditd writes a `DAEMON_END` record when it stops and the kernel writes a `CONFIG_CHANGE` record when rules are removed, and where goat-logship runs both are off the host within seconds, out of the intruder's reach. The alerts are the fast signal, not the evidence: `HostAuditDown` fires within five minutes of auditd stopping and `HostAuditRulesMissing` within ten of the rules going, but they read a health file on the host, which root can rewrite. The lock (`-e 2`) closes the rule deletion path until the next reboot.

The rule count matches rules by key. A second rules file that uses the same STIG keys (a USG or CIS profile, for example) adds to the count and can hide a missing goat rule from `HostAuditRulesMissing`. On such a host, compare `auditctl -l` with the rendered `/etc/audit/rules.d/30-goat-stig.rules` itself.

## Kernel support for runtime detection

Runtime detection that uses Falco's modern eBPF probe needs a kernel with BPF type information (`CONFIG_DEBUG_INFO_BTF=y`, `/sys/kernel/btf/vmlinux`) and BPF ring buffers (Linux 5.8 or later).

| Host class | Kernel | BTF | Modern eBPF probe |
|---|---|---|---|
| OnLogic Karbon, Ubuntu 24.04 | 6.8 generic | Yes | Supported |
| Debian 13 cloud kernel (arm64) | 6.12 cloud | Yes | Supported |

## Operating it

Deploy to each host group:

```bash
ansible-playbook -i <inventory> ops/ansible/goat-auditd-deploy.yml -e target=<group>
```

When `HostAuditDown` fires, treat it as an intrusion until it is explained. Read who stopped auditd (`journalctl -u auditd`, `last`), restart it (`systemctl start auditd`, `augenrules --load`), and search the records shipped before the stop for the `execpriv`, `privilege_modification` and `usergroup_modification` keys.

Roll back: delete `/etc/audit/rules.d/30-goat-stig.rules`, run `auditctl -D` and then `augenrules --load` (the deleted file carried the `-D` that clears the kernel's rules), and stop and disable `goat-auditd-health.timer`.
