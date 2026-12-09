#!/usr/bin/env python3
"""Render the front door's Traefik dynamic file and the zenoh door's haproxy
config the way Ansible does, for the render test and for
roles/traefik/tests/frontdoor-tls13-probe.sh.

  render.py dynamic [--template FILE] [--lab] OUT
  render.py door-haproxy OUT
  render.py relay-health [--template FILE] [--lab] OUT

dynamic: traefik-acme/mgmt-dynamic.yml.j2 with the zenoh door on
(zenoh_door_ingress_enabled). --template renders another copy of the file (the
probe's control renders main's). --lab keeps only `tls` and `tcp`, takes the
ACME resolver off the zenoh door router (the probe serves a static
certificate) and adds an HTTP router on the `default` option set.

door-haproxy: roles/consistency-console/templates/door-haproxy.cfg.j2, one
relay leg, as the hosted aggregator renders it.

relay-health: roles/relay-health/templates/relay-health-traefik-dynamic.yml.j2,
the relay-health public Traefik's routers with every ingest and ntfy on. --lab
takes the ACME resolver off every router (the probe serves a static
certificate) and points every service at one stand-in, http://stub:80.

Needs ansible-playbook.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
DYNAMIC = ANSIBLE / "templates/traefik-acme/mgmt-dynamic.yml.j2"
DOOR_HAPROXY = ANSIBLE / "roles/consistency-console/templates/door-haproxy.cfg.j2"
RELAY_HEALTH = ANSIBLE / "roles/relay-health/templates/relay-health-traefik-dynamic.yml.j2"

DOOR_FQDN = "zenoh-door.zagros.example.org"
RELAY = "relay-a.zagros.example.org"
FRONT_FQDN = "front.zagros.example.org"

SITE_VARS = {
    "site_id": "zagros-b",
    "site_dns_zone": "zagros.example.org",
    "public_mgmt_fqdn": "mgmt.zagros.example.org",
    "tls_root": "/etc/traefik/tls",
    "le_dir": "/opt/mgmt-host/letsencrypt",
    "dynamic_dir": "/etc/traefik/dynamic",
    "acme_email": "acme@example.org",
}
DOOR_VARS = {
    "zenoh_door_ingress_enabled": True,
    "zenoh_door_ingress_fqdn": DOOR_FQDN,
    "zenoh_door_backend_addr": "router:7447",
    "goat_host_etc_dir": "/goat",
}
RELAY_HEALTH_FQDN = "relay-health.zagros-b.mgmt.zagros.example.org"
NTFY_FQDN = "ntfy.zagros-b.mgmt.zagros.example.org"
RELAY_HEALTH_VARS = {
    "relay_health_fqdn": RELAY_HEALTH_FQDN,
    "relay_metrics_ingest_enabled": True,
    "host_net_allowed_names": "mgmt-a",
    "zenoh_health_allowed_names": "mgmt-a",
    "relay_health_cross_fleet_allowed": "zagros-c",
    "ntfy_enabled": True,
    "ntfy_fqdn": NTFY_FQDN,
}
HAPROXY_VARS = {
    "consistency_aggregator_door_name": "zenoh-door",
    "consistency_aggregator_door_sni": DOOR_FQDN,
    "consistency_aggregator_door_relays": [RELAY],
}


def render(template, extra):
    """Render one template through ansible-playbook; extra goes in as extra vars."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars": SITE_VARS,
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % template,
                "dest": str(out), "mode": "0644"}}],
        }]))
        extra_vars = Path(tmp) / "extra.json"
        extra_vars.write_text(json.dumps(extra))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "@%s" % extra_vars, str(play)],
                           capture_output=True, text=True, env=env, cwd=ANSIBLE)
        if p.returncode != 0:
            raise RuntimeError(p.stdout + p.stderr)
        return out.read_text()


def dynamic(template=DYNAMIC, extra=None):
    return yaml.safe_load(render(Path(template).resolve(), dict(DOOR_VARS, **(extra or {}))))


def relay_health(template=RELAY_HEALTH, extra=None):
    return yaml.safe_load(render(Path(template).resolve(), dict(RELAY_HEALTH_VARS, **(extra or {}))))


def relay_health_lab(doc):
    """The relay-health routers as the probe serves them: a static certificate, one stand-in service."""
    routers = doc["http"]["routers"]
    for r in routers.values():
        r["tls"] = {k: v for k, v in r["tls"].items() if k not in ("certResolver", "domains")}
    services = {name: {"loadBalancer": {"servers": [{"url": "http://stub:80"}]}} for name in doc["http"]["services"]}
    out = {"http": {"routers": routers, "services": services},
           "tls": {"certificates": [{"certFile": "/certs/traefik.pem", "keyFile": "/certs/traefik-key.pem"}]}}
    if "tls" in doc:
        out["tls"]["options"] = doc["tls"]["options"]
    return out


def lab(doc):
    """The parts of the rendered file the probe serves, made to run without ACME."""
    tcp = doc["tcp"]
    tls = tcp["routers"]["zenoh-door"]["tls"]
    tls.pop("certResolver", None)
    tls.pop("domains", None)
    return {
        "tls": {"options": doc["tls"]["options"],
                "certificates": [{"certFile": "/certs/traefik.pem", "keyFile": "/certs/traefik-key.pem"}]},
        "tcp": tcp,
        "http": {"routers": {"front": {
            "rule": "Host(`%s`)" % FRONT_FQDN, "entryPoints": ["websecure"],
            "service": "noop@internal", "tls": {}}}},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["dynamic", "door-haproxy", "relay-health"])
    ap.add_argument("out")
    ap.add_argument("--template")
    ap.add_argument("--lab", action="store_true")
    a = ap.parse_args()
    if a.what == "dynamic":
        doc = dynamic(a.template or DYNAMIC)
        text = yaml.safe_dump(lab(doc) if a.lab else doc, sort_keys=False)
    elif a.what == "relay-health":
        doc = relay_health(a.template or RELAY_HEALTH)
        text = yaml.safe_dump(relay_health_lab(doc) if a.lab else doc, sort_keys=False)
    else:
        text = render(DOOR_HAPROXY, HAPROXY_VARS)
    Path(a.out).write_text(text)


if __name__ == "__main__":
    main()
