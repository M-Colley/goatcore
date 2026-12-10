"""NetBird management's release check is answered inside its own container.

NetBird management asks https://pkgs.netbird.io/releases/latest/version at start
and every 30 minutes (version.NewUpdateAndStart), and NetBird has no flag or
environment variable that turns this off. Every compose service that runs
NetBird management maps pkgs.netbird.io to 0.0.0.0 in its extra_hosts: the name
resolves inside the container from /etc/hosts, so no DNS question and no
connection leaves the goatnet, and the check fails at once with "connection
refused". The address belongs to no network.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mesh_allowlist_ingress import ROOT, load_compose  # noqa: E402

MGMT_IMAGE = re.compile(r'NETBIRD_MGMT_IMAGE|netbirdio/management|/netbird-mgmt[:@]')
# The names NetBird management calls on its own account (NetBird's version/update.go).
VENDOR_NAMES = ('pkgs.netbird.io',)


def compose_files():
    """Every compose file goatcore ships that names a NetBird management image."""
    out = []
    for tree in ('ops/compose', 'ops/ansible'):
        for p in sorted((ROOT / tree).rglob('*')):
            if (p.is_file() and re.search(r'compose[^/]*\.ya?ml(\.j2)?$', p.name)
                    and '/tests/' not in str(p)
                    and MGMT_IMAGE.search(p.read_text(errors='replace'))):
                out.append(p)
    return out


def extra_hosts(svc):
    hosts = svc.get('extra_hosts') or []
    if isinstance(hosts, dict):
        return {str(k): str(v) for k, v in hosts.items()}
    return dict(str(h).split(':', 1) for h in hosts if ':' in str(h))


class VersionCheckLocal(unittest.TestCase):
    def test_every_netbird_management_service_answers_its_vendor_names_locally(self):
        seen = 0
        for path in compose_files():
            for name, svc in (load_compose(path).get('services') or {}).items():
                if not MGMT_IMAGE.search(str((svc or {}).get('image', ''))):
                    continue
                seen += 1
                hosts = extra_hosts(svc)
                for vendor in VENDOR_NAMES:
                    self.assertEqual(hosts.get(vendor), '0.0.0.0',
                                     f'{path.relative_to(ROOT)}: service {name}: {vendor}')
        self.assertGreater(seen, 0, 'no NetBird management service found; the guard reads the wrong files')


if __name__ == '__main__':
    unittest.main()
