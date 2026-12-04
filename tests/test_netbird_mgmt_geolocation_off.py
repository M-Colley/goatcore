"""NetBird management starts with its geolocation service off.

At start, NetBird management loads the GeoLite databases into its data
directory and downloads them from pkgs.netbird.io when they are absent. When
that download fails it exits ("could not initialize geolocation service"), so
a goatnet with no route out never brings management up. Nothing in goatcore reads geolocation (no
posture check, ACL or report uses a peer's location), so every compose service
that runs NetBird management sets NB_DISABLE_GEOLOCATION=true, which NetBird
reads and then skips the service.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mesh_allowlist_ingress import ROOT, load_compose  # noqa: E402

MGMT_IMAGE = re.compile(r'NETBIRD_MGMT_IMAGE|netbirdio/management|/netbird-mgmt[:@]')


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


def env_of(svc):
    env = svc.get('environment') or {}
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    return dict(str(e).split('=', 1) if '=' in str(e) else (str(e), '') for e in env)


class GeolocationOff(unittest.TestCase):
    def test_every_netbird_management_service_turns_geolocation_off(self):
        seen = 0
        for path in compose_files():
            for name, svc in (load_compose(path).get('services') or {}).items():
                if not MGMT_IMAGE.search(str((svc or {}).get('image', ''))):
                    continue
                seen += 1
                self.assertEqual(env_of(svc).get('NB_DISABLE_GEOLOCATION', '').lower(), 'true',
                                 f'{path.relative_to(ROOT)}: service {name}')
        self.assertGreater(seen, 0, 'no NetBird management service found; the guard reads the wrong files')


if __name__ == '__main__':
    unittest.main()
