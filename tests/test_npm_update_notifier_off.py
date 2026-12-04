"""A container whose command runs npm does not ask the npm registry for updates.

The Kratos self-service UI image starts with `npm run serve`. npm's update
notifier is on by default, so every start asks registry.npmjs.org whether a
newer npm exists: a call outside the goatnet, and on a goatnet with no route
out, a name its resolver is asked for at every start. Every compose service that
runs that image sets NPM_CONFIG_UPDATE_NOTIFIER to false.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mesh_allowlist_ingress import ROOT, load_compose  # noqa: E402

NPM_IMAGE = re.compile(r'kratos-selfservice-ui-node')


def compose_files():
    """Every compose file goatcore ships that names the image."""
    out = []
    for tree in ('ops/compose', 'ops/ansible'):
        for p in sorted((ROOT / tree).rglob('*')):
            if (p.is_file() and re.search(r'compose[^/]*\.ya?ml(\.j2)?$', p.name)
                    and '/tests/' not in str(p)
                    and NPM_IMAGE.search(p.read_text(errors='replace'))):
                out.append(p)
    return out


def env_of(svc):
    env = svc.get('environment') or {}
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    return dict(str(e).split('=', 1) if '=' in str(e) else (str(e), '') for e in env)


class NpmUpdateNotifier(unittest.TestCase):
    def test_every_service_running_the_npm_image_turns_the_notifier_off(self):
        seen = 0
        for path in compose_files():
            for name, svc in ((load_compose(path).get('services') or {}).items()):
                if not NPM_IMAGE.search(str((svc or {}).get('image', ''))):
                    continue
                seen += 1
                self.assertEqual(env_of(svc).get('NPM_CONFIG_UPDATE_NOTIFIER', '').lower(), 'false',
                                 f'{path.relative_to(ROOT)}: service {name}')
        self.assertGreater(seen, 0, 'no service runs the self-service UI image; the guard reads the wrong files')


if __name__ == '__main__':
    unittest.main()
