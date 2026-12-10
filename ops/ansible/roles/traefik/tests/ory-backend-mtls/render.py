#!/usr/bin/env python3
"""Render the front door's services for Kratos and Hydra for ory-backend-mtls-probe.sh.

Writes <out>/dynamic.yml: the kratos-api and hydra services and their
serversTransports exactly as traefik-acme/mgmt-dynamic.yml.j2 renders them
with traefik_backend_mtls and ory_backend_mtls on, behind two plain routers on
the entry point web, Host(<kratos host>) and Host(<hydra host>).

Usage: render.py <out dir> <kratos host> <hydra host>
Needs: ansible-playbook on PATH, jinja2, pyyaml.
"""
import importlib.util
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[3]


def main():
    if len(sys.argv) != 4:
        sys.exit("usage: render.py <out dir> <kratos host> <hydra host>")
    out, kratos_host, hydra_host = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    spec = importlib.util.spec_from_file_location(
        "front_render", ANSIBLE / "tests/backend-mtls/test_backend_mtls_render.py")
    front = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(front)

    http = yaml.safe_load(front.render(front.DYNAMIC, {
        "traefik_backend_mtls": True, "ory_backend_mtls": True}))["http"]
    dynamic = {"http": {
        "routers": {
            "kratos-api": {"rule": "Host(`%s`)" % kratos_host, "entryPoints": ["web"], "service": "kratos-api"},
            "hydra": {"rule": "Host(`%s`)" % hydra_host, "entryPoints": ["web"], "service": "hydra"},
        },
        "services": {name: http["services"][name] for name in ("kratos-api", "hydra")},
        "serversTransports": {name: http["serversTransports"][name] for name in ("spiffe-kratos", "spiffe-hydra")},
    }}
    (out / "dynamic.yml").write_text(yaml.safe_dump(dynamic, sort_keys=False))
    os.chmod(out / "dynamic.yml", 0o644)


if __name__ == "__main__":
    main()
