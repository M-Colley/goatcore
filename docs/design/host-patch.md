# Host patching that holds goat's pins

`host-patch` brings a host's Ubuntu packages up to date without moving the packages goat pins, one host at a time, and leaves a record of what changed. It is the patching piece of host OS hardening: package removal, the STIG baseline and the host security services are separate roles.

Role: [`ops/ansible/roles/host-patch`](../../ops/ansible/roles/host-patch/). Play: [`ops/ansible/host-patch.yml`](../../ops/ansible/host-patch.yml).

## Status

| Part | Status |
|---|---|
| Check mode: refresh the apt lists, simulate the full upgrade, report and record it | built |
| Apply mode, gated on a named go and the reviewed check | built |
| Holds for `docker_engine_packages` and `netbird`, verified unchanged after the upgrade | built |
| Kernel flavour guard (no new `linux-image-*` flavour after the upgrade) | built |
| Reboot only when apt asks; console-passphrase hosts only with someone at the console | built |
| Health gate before the next host: containers, failed units, mesh | built |
| unattended-upgrades blacklist of the held packages, automatic reboot off | built, off by default (`host_patch_unattended_blacklist`) until it is decided |
| A run against a real host | not built |
| A scheduled run | not built |
| NVIDIA Jetson hosts (`nvidia-l4t-*`) | not built: the role refuses them |

## How a host is patched

1. **Check.** `ansible-playbook host-patch.yml -e target=<host>` reads the installed packages, the running kernel and the installed kernel flavours, refreshes the apt lists with bounded timeouts, and simulates `apt-get full-upgrade`. It reports each package the upgrade would install, upgrade or remove, with its action and both versions, and which pinned packages would move if they were not held. It writes this as `<host>-check-<time>.json` under `host_patch_evidence_dir` on the controller and changes no package.
2. **Go.** The person who approves host changes reviews that JSON and gives a go for that host, with a reference.
3. **Apply.** The same play with `host_patch_apply=true`, `host_patch_go=<reference>` and `host_patch_reviewed_check=<the JSON>`. Before it changes anything, apply checks that the reviewed file is for this host and that the upgrade it would make now is the one in the file. A mirror that moved in between makes it refuse, and the check is run again. It then:
   - records the host's health: running containers, failed systemd units, the mesh's management connection;
   - holds every installed package in `host_patch_hold_packages` (`apt-mark hold`, left in place, as `netbird-client-pin` does for netbird);
   - simulates again with the holds in place and refuses if the result differs from the reviewed upgrade. A held package whose upgrade would pull in a new package causes such a refusal: the check lists the new package, the held simulation does not, and apply stops before the upgrade;
   - runs `apt-get full-upgrade` with bounded apt timeouts, keeping existing configuration files;
   - writes `<host>-apply-<time>.json`: the go, the kernel before, each package changed, added or removed with both versions, the held versions before and after, and whether a reboot is needed;
   - fails if any held package's version changed or a kernel flavour was added. The record is written first, so a failed run still leaves one.
   - when no reboot is needed, runs the health gate described under Reboot straight away, so the next host waits for this one either way.
4. **Reboot**, only when `/var/run/reboot-required` exists. A Raspberry Pi, or a host whose encrypted root `/etc/crypttab` does not unlock by TPM2, waits for a passphrase at its console. The role reboots such a host only with `host_patch_console_attended=true`. Otherwise it fails with the reboot owed and the host still up. After the reboot the role waits until every container that ran before runs again, no unit has failed that had not failed before, and the mesh shows the state it had before. Then it writes `<host>-reboot-<time>.json` with the kernel before and after.

The play runs with `serial: 1` and `any_errors_fatal`, so a host that fails any step stops the run before the next host starts. `target` must name hosts, and apply refuses a target that resolves to more than one host, because a go is given per host.

## What is held

`host_patch_hold_packages` is `docker_engine_packages` (from the deployment's group_vars, else the docker-engine role's defaults file, so the list is written once), `netbird`, and `host_patch_hold_extra` for anything else a deployment pins. When `netbird_version` is set, the role first checks that the installed netbird is that version and leaves moving it to `netbird-client-pin`.

The kernel is not held, so kernel security updates apply. What the role guards is the flavour: an upgrade that would install a kernel of a flavour the host did not have (a generic kernel on a host booting a vendor kernel, say) fails before any reboot.

## Not done here

- Package removal (a separate role with its own keep list).
- NVIDIA Jetson hosts: their kernel and board support packages come from NVIDIA's repository. The role refuses a host with `nvidia-l4t-core` installed.
- Holding packages a deployment pins outside goat's roles: add them to `host_patch_hold_extra`.
