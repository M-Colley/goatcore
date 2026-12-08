"""Every Traefik goatcore configures stays off the internet on its own account.

Traefik checks for a newer release at start and then once a day
(`global.checkNewVersion`, on by default), and can report anonymous usage
(`global.sendAnonymousUsage`). Both reach a server outside the goatnet, and a
goatnet with no route out would ask its resolver for that server's name all
day. Every static configuration goatcore ships turns both off: the command a
compose file gives Traefik, and every Traefik static configuration file.
"""
import re
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mesh_allowlist_ingress import ROOT, compose_files, load_compose  # noqa: E402

SETTINGS = ('checknewversion', 'sendanonymoususage')


def command_problems(args):
    """What a Traefik command line leaves on: each setting must be given as false."""
    given = {}
    for arg in args:
        m = re.match(r'^--global\.([a-z]+)(?:=(.*))?$', arg, re.I)
        if m:
            given[m.group(1).lower()] = (m.group(2) or 'true').strip().lower()
    return [s for s in SETTINGS if given.get(s) != 'false']


def static_file_problems(text):
    """What a Traefik static configuration file leaves on."""
    doc = yaml.safe_load(re.sub(r'\{\{.*?\}\}', 'x', text)) or {}
    glob = {k.lower(): v for k, v in (doc.get('global') or {}).items()}
    return [s for s in SETTINGS if glob.get(s) is not False]


def static_files():
    """Every Traefik static configuration file goatcore ships: a YAML file whose
    top level names entryPoints (a dynamic file never does)."""
    out = []
    for tree in ('ops/ansible', 'ops/compose'):
        for p in sorted((ROOT / tree).rglob('*')):
            if p.is_file() and re.search(r'\.ya?ml(\.j2)?$', p.name) and '/tests/' not in str(p):
                if re.search(r'^entryPoints:', p.read_text(errors='replace'), re.M):
                    out.append(p)
    return out


class TraefikUpdateCheck(unittest.TestCase):
    def test_every_traefik_command_turns_both_off(self):
        seen = 0
        for path in compose_files():
            traefik = (load_compose(path).get('services') or {}).get('traefik') or {}
            args = [str(a) for a in traefik.get('command') or []]
            if not any(a.startswith('--entrypoints.') for a in args):
                continue  # an overlay that does not replace the command
            seen += 1
            self.assertEqual(command_problems(args), [], path.relative_to(ROOT))
        self.assertGreaterEqual(seen, 2, 'expected the base command and the ACME overlay')

    def test_every_traefik_static_file_turns_both_off(self):
        files = static_files()
        # One static file remains (goat-public-mtls-crutch); finding none means the guard reads the wrong files.
        self.assertGreaterEqual(len(files), 1, 'no Traefik static file found; the guard reads the wrong files')
        for path in files:
            self.assertEqual(static_file_problems(path.read_text()), [], path.relative_to(ROOT))

    def test_the_classifiers(self):
        self.assertEqual(command_problems(['--global.checknewversion=false', '--global.sendAnonymousUsage=false']), [])
        self.assertEqual(command_problems(['--global.checknewversion']), list(SETTINGS))
        self.assertEqual(command_problems([]), list(SETTINGS))
        self.assertEqual(static_file_problems('global:\n  checkNewVersion: false\n  sendAnonymousUsage: false\n'), [])
        self.assertEqual(static_file_problems('entryPoints: {}\n'), list(SETTINGS))


if __name__ == '__main__':
    unittest.main()
