# Host package removal

**Scope:** every managed host — x86_64 management hosts (Ubuntu 24.04), Jetson-class arm64 hosts (Ubuntu for Tegra 22.04) and Raspberry Pi 5 edge nodes. Role [`pkg-minimize`](../../ops/ansible/roles/pkg-minimize/), playbook `ops/ansible/pkg-minimize.yml`.

**Status:** built: the role, its plan script, the generated keep list and its CI check. Measured: the plan's decisions and refusals by `tests/test_plan.py`, and simulate, a refused apply, a reviewed apply and a second simulate on a stock Ubuntu 24.04 container by `tests/container-apply.sh` (CI job `pkg-minimize / container`). Not measured on a managed host: each host's first apply follows its own reviewed simulation.

**Related:** [`os-baseline-and-luks.md`](os-baseline-and-luks.md) (what the OS must provide), [`os-release-cadence.md`](os-release-cadence.md).

## Host hardening

Host hardening goes through goat's own roles, each applied by its own playbook. The stock `usg-stig` role and `usg fix` are not run on a goat host: they collide with what goat has already configured.

## Package removal

The role purges the packages a host does not need, so they are neither attack surface nor scan findings, and it never purges a package goat needs.

**The keep list** has three parts. A kept package that is installed is never purged.

| Part | Where | Who changes it |
|---|---|---|
| Always kept: access, the container engine, the mesh client, time, audit, integrity, firewall, disk unlock, the running kernel and firmware, boot and package management; and what a host may boot or reach its network through without any goat role knowing: `mdadm`, `multipath-tools`, `open-iscsi` (a root or data volume), `modemmanager` (a cellular uplink) and `snapd` (its purge removes every installed snap, which the report, a list of dpkg packages, does not show) | `defaults/main.yml`, `pkg_minimize_keep_always` | By review |
| The diagnostic list: the everyday tools the runbooks use (`dig`, `tcpdump`, `strace`, `lsof`, `ethtool`, `curl`, `jq`, `parted` and the rest) | `defaults/main.yml`, `pkg_minimize_keep_diagnostic` | By review |
| Every package a goat role or playbook installs (a `deb:` install names its package in the task's `vars: {pkg_minimize_keep: [...]}`) | `vars/role-installed.yml`, generated | `ops/ci/pkg-minimize-keep-list.py --write`; CI fails when it is stale |

A host can add to the keep list in `pkg_minimize_keep_extra`, each entry with its reason.

**The purge groups** (`pkg_minimize_purge_groups`): first-boot and phone-home services, conveniences and documentation, storage tools no goat host uses (`btrfs-progs`, `xfsprogs`, `ntfs-3g`), cleartext clients and compilers, desktop plumbing, leftovers that scans report, and the radios (Bluetooth and Wi-Fi; the USB network and modem drivers stay). Only installed packages are purged. A package in a group and on the keep list refuses the run.

**Two phases, one host at a time.**

1. **Simulate** (the default). The plan script `files/pkg-minimize-plan.py` runs on the host as the connecting user and only reads: `dpkg-query`, `apt-mark showmanual`, and `apt-get -s purge --no-auto-remove` of the named packages, which is the exact command apply runs. The report, with its sha256, is written on the controller. The run refuses when the purge would take a package no group names, take a keep-list package, or install anything.
2. **Apply.** A person reviews the report and approves its hash for that host. Apply refuses unless `pkg_minimize_approved_sha256` equals the hash of this run's own simulation, so any change to the host's packages or to the lists since the review needs a new review. It then marks the packages the purge orphans manually installed: what `apt-get -s purge --auto-remove` of the named packages takes beyond the purge itself, less what `apt-get -s autoremove` takes already; and every keep-list package autoremove would take. A package of a kernel other than the running one is never marked. So a later `apt autoremove` (`mgmt-host-baseline.yml` runs one) takes nothing more because of the purge and nothing on the keep list, and old kernels stay removable. It writes the pins of the decision at priority −1 before the purge, so a purge that stops part-way leaves what it took pinned and the next run's plan keeps those pins (a pin does not stop a removal). Then it purges the named packages (no autoremove); simulates again to prove nothing named is left and nothing kept is gone; turns recommended and suggested packages off; and fails if a systemd unit failed, or a container that ran at the start of the run (by name) is no longer running.

The hash covers the decision only: each purged package with its version and group, the packages marked manual, the pins, the pins dropped and the recommends setting. The pins are the ones already in the role's pin file, less any package now on the keep list (`unpin`, so the role that needs it can install it again), plus this purge. On the host, `/var/lib/goat/pkg-minimize/` keeps each applied plan and `purged.json`, the packages pinned.
