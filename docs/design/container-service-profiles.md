# Container service profiles

A service profile is a set of per-container settings in a role's compose file that take away what a service does not use: Linux capabilities, privilege gain, a writable root filesystem, and an unbounded process count. Each role's profile sits behind one switch, off by default, and is turned on one host at a time.

The daemon-wide settings that apply to every container on a host are in [container-runtime-settings.md](container-runtime-settings.md); a profile adds the settings that are chosen per service.

Status: designed. This document fixes the settings and the variable names that every role's profile uses.

## Settings

With a role's switch on, each service in its compose file gets these settings. The service's existing memory and CPU limits are kept.

| Setting | Compose key | Effect |
|---|---|---|
| No capabilities | `cap_drop: ["ALL"]` | the process has none of the root capabilities, even when it runs as root |
| No privilege gain | `security_opt: ["no-new-privileges:true"]` | a set-user-ID or file-capability binary cannot raise the process's privileges |
| Read-only root filesystem | `read_only: true`, `tmpfs: ["/tmp"]` | the service writes only to its declared volumes and an in-memory `/tmp` |
| Process limit | `pids` in `deploy.resources.limits` | a fork loop stops at the limit instead of exhausting the host's process table |

A service that needs one capability adds it back with `cap_add`, naming that capability only, and the role states why next to it. A service that writes outside its volumes and `/tmp` gets one more `tmpfs` entry or a declared volume for that path only, with the reason beside it; `read_only` stays on.

The process limit goes inside `deploy.resources.limits` beside the memory and CPU limits. Docker Compose refuses a service-level `pids_limit` when the same service has a `deploy.resources.limits` block, so a profile never uses the top-level key.

## Variables

Each role that carries a profile defines two variables in its `defaults/main.yml`, with its own role prefix:

| Variable | Type | Default | Meaning |
|---|---|---|---|
| `<role>_service_profile` | bool | `false` | turns the profile on for every service in the role's compose file |
| `<role>_service_profile_pids_limit` | map of service name to integer | one entry per service | the process limit of each service |

Each process limit is 4 times the peak process count measured for that service with the profile on, and never below 128. The measurement and its method are written in a comment beside the value.

With the switch off, the role's rendered compose file is byte-identical to the file it wrote before the profile existed. A test in the role's change renders the template both ways and checks that, and checks that every service carries every setting with the switch on.

## Proof before a role's profile is merged

The rendered compose file with the switch on runs with the role's pinned images, and these are read:

- each service's health endpoint answers;
- each service's writes land and survive a restart of its container;
- no service logs "read-only file system" or "permission denied";
- each running container reports a read-only root, `no-new-privileges`, its process limit and its memory limit, and no capability beyond those the role adds back;
- the peak process count per service, for its limit.

## Rollout

Per host, after the host's go:

1. Set `<role>_service_profile: true` in the host's vars.
2. The role's render test has shown that the switch adds only the profile keys; nothing is run against the host before the apply.
3. Apply. Compose recreates the role's containers once.
4. Read each service's health endpoint.

Turning the switch off and applying again recreates the containers without the profile.
