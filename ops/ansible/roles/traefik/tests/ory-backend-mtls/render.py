#!/usr/bin/env python3
"""Render the front door's services for Kratos and Hydra for ory-backend-mtls-probe.sh.

With traefik_backend_mtls and ory_backend_mtls on, it takes the services to
Kratos and Hydra and their serversTransports exactly as a template renders
them and puts them behind plain routers on the entry point web:

  acme  <out>/dynamic.yml from traefik-acme/mgmt-dynamic.yml.j2 (kratos-api,
        hydra), routers Host(<kratos host>) and Host(<hydra host>)
  lan   <out>/dynamic.yml from lan-traefik/lan-mgmt-dynamic.yml.j2
        (lan-kratos-api, lan-hydra), the same two routers
  both  <out>/acme.yml as acme and <out>/lan.yml as lan, its routers on
        Host(lan-<kratos host>) and Host(lan-<hydra host>): the two files a
        management host with both front doors holds in /etc/traefik/dynamic,
        each naming the transports spiffe-kratos and spiffe-hydra

Usage: render.py <out dir> <kratos host> <hydra host> [acme|lan|both]
Needs: ansible-playbook on PATH, jinja2, pyyaml.
"""
import importlib.util
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[3]


ON = {"traefik_backend_mtls": True, "ory_backend_mtls": True}
TRANSPORTS = ("spiffe-kratos", "spiffe-hydra")


def front_door(front, template, extra, prefix, kratos_host, hydra_host):
    http = yaml.safe_load(front.render(template, dict(extra, **ON)))["http"]
    kratos, hydra = prefix + "kratos-api", prefix + "hydra"
    return {"http": {
        "routers": {
            kratos: {"rule": "Host(`%s`)" % kratos_host, "entryPoints": ["web"], "service": kratos},
            hydra: {"rule": "Host(`%s`)" % hydra_host, "entryPoints": ["web"], "service": hydra},
        },
        "services": {name: http["services"][name] for name in (kratos, hydra)},
        "serversTransports": {name: http["serversTransports"][name] for name in TRANSPORTS},
    }}


def write(path, dynamic):
    path.write_text(yaml.safe_dump(dynamic, sort_keys=False))
    os.chmod(path, 0o644)


def main():
    if len(sys.argv) not in (4, 5) or (len(sys.argv) == 5 and sys.argv[4] not in ("acme", "lan", "both")):
        sys.exit("usage: render.py <out dir> <kratos host> <hydra host> [acme|lan|both]")
    out, kratos_host, hydra_host = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    which = sys.argv[4] if len(sys.argv) == 5 else "acme"
    spec = importlib.util.spec_from_file_location(
        "front_render", ANSIBLE / "tests/backend-mtls/test_backend_mtls_render.py")
    front = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(front)

    acme = (front.DYNAMIC, {}, "")
    lan = (front.LAN_DYNAMIC, front.LAN_VARS, "lan-")
    if which == "acme":
        write(out / "dynamic.yml", front_door(front, *acme, kratos_host, hydra_host))
    elif which == "lan":
        write(out / "dynamic.yml", front_door(front, *lan, kratos_host, hydra_host))
    else:
        write(out / "acme.yml", front_door(front, *acme, kratos_host, hydra_host))
        write(out / "lan.yml", front_door(front, *lan, "lan-" + kratos_host, "lan-" + hydra_host))


if __name__ == "__main__":
    main()
