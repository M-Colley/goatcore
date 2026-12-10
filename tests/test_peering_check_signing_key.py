"""`mint-peering-leaves.sh --check-signing-key <cert>` (ADR 1242, announce):
the CA key phase 8 reaches (FED_CA_KEY, or the opt-in age key) is reached the
same way, must be the key of the CA in <cert>, and signs a throwaway request,
which is verified and thrown away. Nothing is kept: an opened age key's private
copy is removed, and no file is written anywhere else. No live CA or deployment.

A stand-in `age` (it "decrypts" by copying, and only for the identity file that
says `good`) runs wherever OpenSSL does.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'ops/federation/standup/mint-peering-leaves.sh'

FAKE_AGE = r'''#!/usr/bin/env bash
set -eu
id=""; out=""; in=""
while [ $# -gt 0 ]; do
  case "$1" in
    -d) shift ;;
    -i) id="$2"; shift 2 ;;
    -o) out="$2"; shift 2 ;;
    --) in="$2"; shift 2 ;;
    *) in="$1"; shift ;;
  esac
done
[ "$(cat "$id")" = good ] || { echo "age: error: no identity matched any of the recipients" >&2; exit 1; }
cp "$in" "$out"
'''


def files_under(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob('*'))


@unittest.skipUnless(shutil.which('openssl'), 'OpenSSL is required')
class CheckSigningKey(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ca = self.root / 'next-ca.pem'
        self.key = self.root / 'next-ca-key.pem'
        self.other = self.root / 'other-key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-nodes', '-keyout', str(self.key), '-out', str(self.ca), '-days', '365',
                        '-subj', '/CN=Next-CA', '-addext', 'basicConstraints=critical,CA:TRUE'],
                       capture_output=True, check=True)
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-out', str(self.other)], capture_output=True, check=True)
        der = subprocess.check_output(['openssl', 'x509', '-in', str(self.ca), '-outform', 'DER'])
        self.fp = 'sha256:' + hashlib.sha256(der).hexdigest()
        self.tmp = self.root / 'key-tmp'
        self.tmp.mkdir()
        self.work = self.root / 'cwd'
        self.work.mkdir()
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'age').write_text(FAKE_AGE)
        (bin_dir / 'age').chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        self.age_file = self.root / 'ca.key.age'
        shutil.copy(self.key, self.age_file)
        self.good = self.root / 'good-identity.txt'
        self.good.write_text('good')

    def run_check(self, cert=None, **env):
        e = {'PATH': self.path, 'HOME': str(self.root), 'TMPDIR': str(self.tmp)}
        e.update({k: str(v) for k, v in env.items()})
        before = files_under(self.root)
        r = subprocess.run(['bash', str(SCRIPT), '--check-signing-key', str(cert or self.ca)],
                           cwd=self.work, env=e, capture_output=True, text=True)
        self.assertEqual(files_under(self.root), before, 'the check left or removed a file: ' + r.stdout + r.stderr)
        return r

    def test_a_key_file_of_the_ca_signs_and_nothing_is_kept(self):
        r = self.run_check(FED_CA_KEY=self.key)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('signs under ' + self.fp, r.stdout)

    def test_another_key_is_refused(self):
        r = self.run_check(FED_CA_KEY=self.other)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('is not the key of', r.stderr)

    def test_no_key_is_refused_naming_where_it_is_looked_for(self):
        r = self.run_check()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('FED_CA_KEY', r.stderr)

    def test_the_age_key_is_opened_checked_and_removed(self):
        r = self.run_check(FED_CA_KEY_FROM_AGE=1, FED_CA_KEY_AGE=self.age_file,
                           FED_AGE_IDENTITY=self.good, FED_CA_KEY_TMP=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('signs under ' + self.fp, r.stdout)
        self.assertEqual(files_under(self.tmp), [], 'the opened key was left behind')

    def test_the_age_key_without_the_opt_in_is_refused(self):
        r = self.run_check(FED_CA_KEY_AGE=self.age_file, FED_AGE_IDENTITY=self.good)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('FED_CA_KEY_FROM_AGE', r.stderr)

    def test_a_certificate_file_holding_a_key_is_refused(self):
        both = self.root / 'both.pem'
        both.write_bytes(self.ca.read_bytes() + self.key.read_bytes())
        r = self.run_check(cert=both, FED_CA_KEY=self.key)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('certificate alone', r.stderr)


if __name__ == '__main__':
    unittest.main()
