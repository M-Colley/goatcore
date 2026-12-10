#!/usr/bin/env python3
"""Render both ends of the front door's hop to the admit door's sign-in for listener-mtls-probe.sh.

Writes <out>/door.env (oauth2-proxy-surface.env.j2 through ansible-playbook, as
the role renders it for the admit door of a service named wiki, with
oauth2_proxy_surface_listener_mtls on and the upstream at <upstream host:port>
over plain HTTP) and <out>/dynamic.yml: the admit door's Traefik service and
its serversTransport exactly as traefik-acme/mgmt-dynamic.yml.j2 renders them
with traefik_backend_mtls and admit_door_listener_mtls on, behind one plain
router on the entry point web for Host(<host>).

Usage: render.py <out dir> <host> <upstream host> <upstream port>
Needs: ansible-playbook on PATH, jinja2, pyyaml.
"""
import importlib.util
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    if len(sys.argv) != 5:
        sys.exit("usage: render.py <out dir> <host> <upstream host> <upstream port>")
    out, host, up_host, up_port = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    o2p = load("o2p_render", ANSIBLE / "tests/oauth2-proxy-upstream-mtls/test_upstream_mtls_render.py")
    front = load("front_render", ANSIBLE / "tests/backend-mtls/test_backend_mtls_render.py")

    env = o2p.render(o2p.ENV, dict(
        o2p.DOOR,
        oauth2_proxy_surface_upstream_host=up_host,
        oauth2_proxy_surface_upstream_port=up_port,
        oauth2_proxy_surface_upstream_mtls=False,
        oauth2_proxy_surface_listener_mtls=True,
        oauth2_proxy_surface_pass_id_token=True,
        oauth2_proxy_surface_session_cookie_minimal=False,
    ))
    (out / "door.env").write_text(env)

    http = yaml.safe_load(front.render(front.DYNAMIC, {
        "traefik_backend_mtls": True, "admit_door_listener_mtls": True,
        "external_service_wiki": {"name": "wiki", "door": "admit", "backend_url": "http://192.0.2.10:8080"},
    }))["http"]
    dynamic = {"http": {
        "routers": {"ext-wiki": {"rule": "Host(`%s`)" % host, "entryPoints": ["web"], "service": "ext-wiki"}},
        "services": {"ext-wiki": http["services"]["ext-wiki"]},
        "serversTransports": {"spiffe-oauth2-proxy-ext-wiki": http["serversTransports"]["spiffe-oauth2-proxy-ext-wiki"]},
    }}
    (out / "dynamic.yml").write_text(yaml.safe_dump(dynamic, sort_keys=False))
    for p in ("door.env", "dynamic.yml"):
        os.chmod(out / p, 0o644)


if __name__ == "__main__":
    main()
