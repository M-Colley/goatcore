"""No two services of a management host's compose files publish the same host port.

Two services that publish one host address and port cannot both run: the second
container fails with "port is already allocated". The SPIRE server's federation
bundle endpoint is the case that made this a check: the container listens on 8443,
which Traefik's enrollment entrypoint already publishes on the host's loopback, so
the SPIRE role publishes the endpoint on another host port.

Read: every compose file under ops/compose/mgmt-host/ (a Jinja template among them
that publishes no port is left out), with each `${VAR:-default}` taken at its default, and the SPIRE role's bundle-endpoint overlay at the role's
defaults. A port published on every address (no address, or 0.0.0.0) collides with
the same port on any address.

Run: python3 -m pytest tests/test_mgmt_host_compose_host_ports.py
"""
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "ops/compose/mgmt-host"
SPIRE_DEFAULTS = ROOT / "ops/ansible/roles/spire/defaults/main.yml"


def defaults(text):
    return re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]*)\}", r"\1", text)


def host_side(port):
    """(address, host port) of a compose short-form port, or None for a container-only port."""
    parts = str(port).split("/")[0].split(":")
    if len(parts) == 3:
        return parts[0], parts[1]
    if len(parts) == 2:
        return "0.0.0.0", parts[0]
    return None


def published():
    out = []
    for f in sorted(COMPOSE.glob("*.yml")):
        text = f.read_text()
        try:
            doc = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            # A Jinja template named .yml (rendered by its role) that publishes
            # no port is left out; any other file must parse.
            if "{{" in text and "ports:" not in text:
                continue
            raise
        for name, svc in (doc.get("services") or {}).items():
            for p in (svc or {}).get("ports") or []:
                hs = host_side(defaults(p if isinstance(p, str) else str(p)))
                if hs:
                    out.append((f.name, name, hs))
    d = yaml.safe_load(SPIRE_DEFAULTS.read_text())
    out.append(("roles/spire docker-compose.spire-bundle.yml", "spire-server",
                (str(d["spire_federation_bundle_host_bind"]), str(d["spire_federation_bundle_host_port"]))))
    return out


class HostPorts(unittest.TestCase):
    def test_no_two_services_publish_one_host_port(self):
        seen = {}
        clashes = []
        for where, svc, (addr, port) in published():
            for (a, p), first in seen.items():
                if p == port and (a == addr or "0.0.0.0" in (a, addr)) and first[1] != svc:
                    clashes.append(f"{svc} ({where}) and {first[1]} ({first[0]}) both publish {addr}:{port}")
            seen.setdefault((addr, port), (where, svc))
        self.assertEqual(clashes, [])

    def test_the_bundle_endpoint_is_not_on_traefiks_port(self):
        d = yaml.safe_load(SPIRE_DEFAULTS.read_text())
        self.assertNotEqual(str(d["spire_federation_bundle_host_port"]), "8443")


if __name__ == "__main__":
    unittest.main()
