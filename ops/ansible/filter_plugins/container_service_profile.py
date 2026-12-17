# SPDX-License-Identifier: Apache-2.0
"""
Render a container service profile into a role's compose template.

docs/design/container-service-profiles.md fixes the settings and the variable
names. These filters write those settings, so every role that carries a
profile writes the same keys the same way:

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

container_service_profile(service, cap_add=[], tmpfs=[], indent=4) returns the
service-level lines: cap_drop ALL, cap_add (only when the service adds a
capability back), security_opt no-new-privileges, read_only, and an in-memory
/tmp followed by any other path the service writes outside its volumes.

container_service_profile_pids(service, table, indent=10) returns the `pids:` line
for deploy.resources.limits, from the role's <role>_service_profile_pids_limit map.
Compose refuses a service-level pids_limit beside deploy.resources.limits, so the
limit is only ever written there.

The render fails, rather than writing a weaker profile, when the service has no
entry in the pids map, when a limit is below the floor of 128, when cap_add
names ALL or anything that is not a Linux capability, or when a tmpfs path is
not an absolute path.
"""

import re

PIDS_FLOOR = 128
# The Linux capabilities (capabilities(7)); Compose accepts each with or without CAP_.
CAPABILITIES = frozenset("""
    AUDIT_CONTROL AUDIT_READ AUDIT_WRITE BLOCK_SUSPEND BPF CHECKPOINT_RESTORE CHOWN
    DAC_OVERRIDE DAC_READ_SEARCH FOWNER FSETID IPC_LOCK IPC_OWNER KILL LEASE
    LINUX_IMMUTABLE MAC_ADMIN MAC_OVERRIDE MKNOD NET_ADMIN NET_BIND_SERVICE
    NET_BROADCAST NET_RAW PERFMON SETFCAP SETGID SETPCAP SETUID SYS_ADMIN SYS_BOOT
    SYS_CHROOT SYS_MODULE SYS_NICE SYS_PACCT SYS_PTRACE SYS_RAWIO SYS_RESOURCE
    SYS_TIME SYS_TTY_CONFIG SYSLOG WAKE_ALARM
""".split())
_PATH = re.compile(r"^/[A-Za-z0-9_./-]*$")

try:  # Ansible reports this as a failed render with the message intact
    from ansible.errors import AnsibleFilterError as _RenderError
except ImportError:  # the unit tests import this file without Ansible
    _RenderError = ValueError


class ServiceProfileError(_RenderError):
    pass


def _service_name(service):
    if not isinstance(service, str) or not service.strip():
        raise ServiceProfileError(f"service name must be a non-empty string, got {service!r}")
    return service


def _cap_list(service, cap_add):
    if cap_add is None:
        return []
    if isinstance(cap_add, str) or not isinstance(cap_add, (list, tuple)):
        raise ServiceProfileError(f"{service}: cap_add must be a list of capability names, got {cap_add!r}")
    caps = []
    for cap in cap_add:
        if cap in ("ALL", "CAP_ALL"):
            raise ServiceProfileError(f"{service}: cap_add ALL undoes cap_drop ALL; name the one capability the service needs")
        if not isinstance(cap, str) or cap.removeprefix("CAP_") not in CAPABILITIES:
            raise ServiceProfileError(f"{service}: cap_add entry {cap!r} is not a Linux capability name")
        if cap not in caps:
            caps.append(cap)
    return caps


def _tmpfs_list(service, tmpfs):
    paths = ["/tmp"]
    if tmpfs is None:
        return paths
    if isinstance(tmpfs, str) or not isinstance(tmpfs, (list, tuple)):
        raise ServiceProfileError(f"{service}: tmpfs must be a list of absolute paths, got {tmpfs!r}")
    for path in tmpfs:
        # One trailing slash is allowed; an empty, "." or ".." segment is not.
        segments = path.removesuffix("/").split("/")[1:] if isinstance(path, str) else []
        if not isinstance(path, str) or not _PATH.match(path) or path == "/" \
                or any(seg in ("", ".", "..") for seg in segments):
            raise ServiceProfileError(f"{service}: tmpfs entry {path!r} is not an absolute path below /")
        path = path.removesuffix("/")
        if path not in paths:
            paths.append(path)
    return paths


def _quoted(items):
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


def container_service_profile(service, cap_add=None, tmpfs=None, indent=4):
    service = _service_name(service)
    caps = _cap_list(service, cap_add)
    paths = _tmpfs_list(service, tmpfs)
    pad = " " * int(indent)
    lines = [f'{pad}cap_drop: ["ALL"]']
    if caps:
        lines.append(f"{pad}cap_add: {_quoted(caps)}")
    lines += [
        f'{pad}security_opt: ["no-new-privileges:true"]',
        f"{pad}read_only: true",
        f"{pad}tmpfs: {_quoted(paths)}",
    ]
    return "\n".join(lines)


def container_service_profile_pids(service, table, indent=10):
    service = _service_name(service)
    if not isinstance(table, dict):
        raise ServiceProfileError(f"{service}: the pids limit map must be a mapping of service name to integer, got {table!r}")
    if service not in table:
        raise ServiceProfileError(f"{service}: no entry in the role's service_profile_pids_limit map; measure the service's peak process count first")
    value = table[service]
    if isinstance(value, bool):
        raise ServiceProfileError(f"{service}: pids limit must be an integer, got {value!r}")
    try:
        limit = int(value)
    except (TypeError, ValueError):
        raise ServiceProfileError(f"{service}: pids limit must be an integer, got {value!r}") from None
    if str(limit) != str(value).strip():
        raise ServiceProfileError(f"{service}: pids limit must be an integer, got {value!r}")
    if limit < PIDS_FLOOR:
        raise ServiceProfileError(f"{service}: pids limit {limit} is below the floor of {PIDS_FLOOR}")
    return f"{' ' * int(indent)}pids: {limit}"


class FilterModule:
    def filters(self):
        return {
            "container_service_profile": container_service_profile,
            "container_service_profile_pids": container_service_profile_pids,
        }
