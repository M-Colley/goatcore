# Container service profiles

A service profile is a set of per-container settings in a role's compose file that take away what a service does not use: Linux capabilities, privilege gain, a writable root filesystem, and an unbounded process count. Each role's profile sits behind one switch, off by default, and is turned on one host at a time.

The daemon-wide settings that apply to every container on a host are in [container-runtime-settings.md](container-runtime-settings.md); a profile adds the settings that are chosen per service.

Status: the settings and variable names are designed; the renderer and the CI check below are built. Five roles carry a profile, each with its switch off by default: time-health, presence-health, mesh-health, fabric-health and audit-subscriber. Every other role, spire among them, is not converted yet.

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

## Rendering a profile

Status: built.

A role's compose template writes its profile through two Ansible filters in `ops/ansible/filter_plugins/container_service_profile.py`, so every role writes the same keys the same way:

```jinja
services:
  web:
    image: "{{ example_web_image }}"
{% if example_service_profile | bool %}
{{ 'web' | container_service_profile }}
{% endif %}
    deploy:
      resources:
        limits:
          memory: "{{ example_web_memory_limit }}"
{% if example_service_profile | bool %}
{{ 'web' | container_service_profile_pids(example_service_profile_pids_limit) }}
{% endif %}
```

| Filter | Writes |
|---|---|
| `container_service_profile(service, cap_add=[], tmpfs=[])` | `cap_drop`, `cap_add` (only when the service adds a capability back), `security_opt`, `read_only`, and `tmpfs` with `/tmp` first and then any other path the service writes outside its volumes |
| `container_service_profile_pids(service, <role>_service_profile_pids_limit)` | the `pids:` line inside `deploy.resources.limits` |

The render fails, and nothing is written, when the service has no entry in the pids map, when a limit is below 128 or is not an integer, when `cap_add` names `ALL` or anything that is not a Linux capability, or when a `tmpfs` entry is not an absolute path. With the switch off neither filter is called, so the file is byte-identical to the template without the profile. `tests/test_container_service_profile_render.py` renders a fixture role through `ansible-playbook` both ways and checks this.

## Every service names a profile

Status: built.

`ops/ci/check-compose-security-profile.sh` runs in CI's tree guards. Every service in every compose file and compose template under `ops/` (test fixtures excepted) must carry a profile:

- in a Jinja template, both filters called once with the same service name (a call inside a Jinja comment or on a commented-out line does not count), the role's `defaults/main.yml` setting `<role>_service_profile: false` and holding the service as a direct key of `<role>_service_profile_pids_limit`;
- in a plain compose file, the settings written out: `cap_drop` ALL, `no-new-privileges:true` in `security_opt`, `read_only: true`, `/tmp` in `tmpfs`, and `pids` in `deploy.resources.limits`. The check reads each setting's value by its place under the service; a setting may carry a trailing comment, and a setting written only in a comment does not count.

A service-level `pids_limit` is refused everywhere, and so is a `services` key written in flow style or a compose file written as one flow mapping, which the check cannot read; a quoted `services` key, and one followed by a comment, is read. A flow-style process-limit map counts only its own keys, not keys nested under them. A file in which the check finds no service it can read fails, whatever its form, including one that only includes other files. Two files whose names match a compose file's are not compose files: the check names them by their full path and skips only those. Under `services`, the check reads each line with its Jinja statements and comments removed and each expression's text set aside. Each service is a key on its own line, with no text beside the expressions in its name. The statements that may stand under `services` are `if`, `elif`, `else`, `endif`, `for`, `endfor` and a `set` that assigns on one line, none with whitespace control. A line that holds only expressions is a profile filter call and nothing else, or, under `ports`, a call of a macro each of whose definitions in the same file writes only list entries, with no backslash in its arguments and no `set` or `for` statement or macro parameter naming it again; each definition runs to its own `endmacro` statement. A statement or comment alone on its line starts at column 0 with nothing after it. In an `if` or `for` block that holds a top-level key, the first text after each of its `elif`, `else` and end statements is neither indented under `services` nor a line of expressions. Anywhere in a compose template the statements accepted are `if`, `elif`, `else`, `endif`, `for`, `endfor`, `set`, `macro` and `endmacro`; a template may not load another template, hold a `raw` block, or set Jinja options on its first line. Files whose services are not converted yet are listed in `ops/ci/compose-security-profile.allow`. A file leaves the list when its services are converted: the check fails while a converted or missing file is still listed. The check does not refuse a line added to the list; an added line shows in review.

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
