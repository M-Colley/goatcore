#!/usr/bin/env python3
"""Cut postgres-a and spire-server out of `docker compose config --format json`.

usage: derive.py PROJECT SERVER_CONF [PASSWD] < config.json > compose.json

Keeps from ops/compose/mgmt-host/docker-compose.yml and docker-compose.spire.yml
what decides who reaches postgres-a's socket and in which order the two
containers start: images, commands, environment, healthchecks, depends_on and
the named volumes. Ports, networks, resource limits and host paths are left
out so the project runs anywhere. Container names take the project as a prefix.
spire-server reads SERVER_CONF and keeps its data in a tmpfs. PASSWD, when
given, is mounted as postgres-a's /etc/passwd.
"""
import json
import sys

project, server_conf = sys.argv[1], sys.argv[2]
passwd = sys.argv[3] if len(sys.argv) > 3 else ""
cfg = json.load(sys.stdin)
keep = ("image", "command", "entrypoint", "environment", "healthcheck", "depends_on", "user")


def named_volumes(svc):
    return [v for v in svc.get("volumes", []) if v.get("type") == "volume"]


out = {"name": project, "services": {}, "volumes": {}}
for name in ("postgres-a", "spire-server"):
    svc = cfg["services"][name]
    new = {k: svc[k] for k in keep if svc.get(k) is not None}
    new["container_name"] = f"{project}-{name}"
    new["volumes"] = named_volumes(svc)
    if name == "spire-server":
        new["depends_on"] = {k: v for k, v in svc.get("depends_on", {}).items() if k == "postgres-a"}
        new["volumes"].append({"type": "bind", "source": server_conf,
                               "target": "/run/spire/config/server.conf", "read_only": True})
        new["tmpfs"] = ["/opt/spire/data/server:uid=1000,gid=1000"]
    if name == "postgres-a" and passwd:
        new["volumes"].append({"type": "bind", "source": passwd, "target": "/etc/passwd", "read_only": True})
    out["services"][name] = new
    for v in named_volumes(svc):
        out["volumes"][v["source"]] = {}
json.dump(out, sys.stdout, indent=2)
