# Container runtime settings

The Docker daemon settings that harden every container on a host, written by the `docker-engine` role into `/etc/docker/daemon.json`. The host itself (disk layout, `data-root`, the containerd root) is in [os-baseline-and-luks.md](os-baseline-and-luks.md).

Status: built, off by default. The behaviour through reload, restart and a cold start below was measured on Docker 29.10.

## Settings

With `docker_engine_runtime_hardening: true` in a host's vars, the role adds four settings. Each has its own variable in the role's defaults.

| Setting | Variable | Value | Effect |
|---|---|---|---|
| `live-restore` | `docker_engine_live_restore` | `true` | containers keep running while dockerd restarts or upgrades |
| `no-new-privileges` | `docker_engine_no_new_privileges` | `true` | a container process cannot gain privileges through a set-user-ID or file-capability binary |
| `icc` | `docker_engine_icc` | `false` | containers on Docker's default bridge cannot reach each other; a compose project's own network is not affected |
| `userland-proxy` | `docker_engine_userland_proxy` | `false` | published ports are forwarded by the kernel, not by a `docker-proxy` process per port |

Off, `daemon.json` is byte-identical to what the role wrote before the switch, and the role's restart handler behaves as before. The switch is turned on one host at a time. With the switch on, `docker_engine_live_restore` must stay `true`: the role restarts dockerd to apply the settings, and only live-restore keeps containers running through that restart, so the role refuses to run without it.

## Before anything is written

The role lists the running containers the settings change: those on the default bridge, those running as a non-root user, those with published ports, privileged ones, and any with an unconfined seccomp or AppArmor profile. The list is read-only, so a check run (`--check --diff`) shows it beside the diff of `daemon.json`.

## Applying

1. The role writes `daemon.json` without notifying the restart handler, which would restart dockerd before `live-restore` is in force and stop every container.
2. After the `data-root` and containerd root guards, it reloads dockerd. `live-restore` is one of the settings a reload applies; the others in the file are left for the restart.
3. It refuses to go on unless the daemon reports `live-restore`.
4. It restarts dockerd once. Running containers keep running and their published ports keep answering.
5. It fails unless the running daemon reports `live-restore`, `no-new-privileges`, Docker's default seccomp profile, and AppArmor where the kernel runs it.

A restart is due when the run changed `daemon.json`, or when the running daemon does not report `live-restore` or `no-new-privileges` as configured (a run that wrote the file and stopped before its restart).

## When each setting takes effect

| Setting | Takes effect |
|---|---|
| `live-restore` | at the reload |
| `no-new-privileges` | for each container when it is next recreated |
| `icc`, `userland-proxy` | at the host's next reboot |

`icc` and `userland-proxy` belong to Docker's default bridge. A restart under `live-restore` keeps the bridge as it was while containers run, so both apply when dockerd next starts with no container running. Until then the role reports them as pending, and it does not restart dockerd for them.

## Turning it off

Switching it off writes the earlier `daemon.json` and restarts dockerd through the handler. dockerd then starts without `live-restore` and stops the running containers, as that handler always has.

## Not applied

User-namespace remapping (`userns-remap`) is not applied. It changes the owner of every file a container writes to a host directory, so every bind-mounted directory of every goat service would need its ownership changed.
