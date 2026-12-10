"""Real OpenSSL regression tests for phase-8 reruns; no live CA or deployment."""
import hashlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'ops/federation/standup/mint-peering-leaves.sh'


@unittest.skipUnless(shutil.which('openssl'), 'OpenSSL is required')
class CertificateReuse(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / 'leaves'
        self.ca = self.root / 'ca.pem'
        self.key = self.root / 'ca-key.pem'
        self.make_ca(self.ca, self.key)
        self.agreement = self.root / 'agreement.json'
        self.agreement.write_text(json.dumps({
            'parties': [{'sovereign_id': 'xaa', 'ca_fingerprint': 'sha256:' + hashlib.sha256(
                subprocess.check_output(['openssl', 'x509', '-in', str(self.ca), '-outform', 'DER'])
            ).hexdigest()}, {'sovereign_id': 'xab'}],
            'transport': {'link_subnet': '169.254.10.0/31'},
        }))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('FED_')}
        self.args = ['bash', str(SCRIPT), str(self.agreement), str(self.out),
                     '--as', 'xaa', '--ca-cert', str(self.ca),
                     '--core-cn', 'router', '--core-san', 'core.example.test']

    def command(self, args):
        return subprocess.run(args, capture_output=True, text=True, check=True)

    def make_ca(self, cert, key):
        self.command(['openssl', 'req', '-x509', '-newkey', 'ec',
                      '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
                      '-keyout', str(key), '-out', str(cert), '-days', '365',
                      '-subj', '/CN=Test-CA', '-addext', 'basicConstraints=critical,CA:TRUE'])

    def invoke(self, *extra, with_key=True, ok=True):
        args = self.args + (['--ca-key', str(self.key)] if with_key else []) + list(extra)
        result = subprocess.run(args, env=self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def snapshot(self):
        return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(),
                         p.stat().st_mtime_ns, p.stat().st_mode & 0o777)
                for p in self.out.glob('*.pem')}

    def test_rerun_reuses_all_leaves_without_signing_key(self):
        self.invoke()
        before = self.snapshot()
        self.assertEqual(len(before), 9)  # four pairs and our CA
        result = self.invoke(with_key=False)
        self.assertEqual(before, self.snapshot())
        self.assertIn('reused', result.stdout.lower())

    def test_rerun_with_signing_key_is_also_a_noop(self):
        self.invoke()
        before = self.snapshot()
        self.invoke()
        self.assertEqual(before, self.snapshot())

    def test_partial_pair_refuses_without_touching_other_leaves(self):
        self.invoke()
        (self.out / 'core-key.pem').unlink()
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_mismatched_key_refuses_without_touching_other_leaves(self):
        self.invoke()
        shutil.copyfile(self.out / 'peering-inward-key.pem', self.out / 'core-key.pem')
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_changed_san_refuses_before_any_leaf_is_replaced(self):
        self.invoke()
        before = self.snapshot()
        self.invoke('--core-san', 'other.example.test', ok=False)
        self.assertEqual(before, self.snapshot())

    def test_different_ca_with_same_subject_is_refused(self):
        self.invoke()
        before = self.snapshot()
        other_ca, other_key = self.root / 'other.pem', self.root / 'other-key.pem'
        self.make_ca(other_ca, other_key)
        self.invoke('--ca-cert', str(other_ca), '--ca-key', str(other_key), ok=False)
        self.assertEqual(before, self.snapshot())

    def test_insufficient_lifetime_requires_explicit_action(self):
        self.invoke()
        before = self.snapshot()
        self.invoke('--min-valid-seconds', str(91 * 86400), ok=False)
        self.assertEqual(before, self.snapshot())

    def test_explicit_rotation_replaces_keys_and_removes_the_previous_set_once_committed(self):
        self.invoke()
        before = self.snapshot()
        result = self.invoke('--rotate')
        after = self.snapshot()
        # Rotation replaces the leaves; our CA is the agreement's and stays.
        self.assertEqual(before.pop('our-ca.pem'), after['our-ca.pem'])
        for name in before:
            self.assertNotEqual(before[name][0], after[name][0], name)
        # The previous pairs are kept only while the rotation is under way.
        self.assertFalse(list(self.out.glob('.previous-*')))
        self.assertFalse((self.out / '.rotation-pending').exists())
        self.assertIn('previous pairs removed', result.stdout)
        self.invoke(with_key=False)

    def test_missing_leaf_is_issued_without_replacing_valid_pairs(self):
        self.invoke()
        (self.out / 'republisher.pem').unlink()
        (self.out / 'republisher-key.pem').unlink()
        before = self.snapshot()
        self.invoke()
        for name, details in before.items():
            self.assertEqual(details, self.snapshot()[name], name)

    def replace_core_certificate(self, cn='router', eku='serverAuth,clientAuth', days='90', ca=None, ca_key=None):
        csr, ext = self.root / 'replacement.csr', self.root / 'replacement.ext'
        self.command(['openssl', 'req', '-new', '-key', str(self.out / 'core-key.pem'),
                      '-out', str(csr), '-subj', '/CN=' + cn])
        ext.write_text('subjectAltName=DNS:router,DNS:core.example.test\n'
                       'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n'
                       'extendedKeyUsage=' + eku + '\n')
        if days == 'expired':
            database = self.root / 'index.txt'
            database.write_text('')
            serial = self.root / 'serial'
            serial.write_text('01\n')
            config = self.root / 'ca.conf'
            config.write_text('[ca]\ndefault_ca=test\n[test]\n'
                              f'database={database}\nserial={serial}\n'
                              f'new_certs_dir={self.root}\ncertificate={self.ca}\n'
                              f'private_key={self.key}\ndefault_md=sha256\n'
                              'policy=names\nx509_extensions=leaf\n[names]\n'
                              'commonName=supplied\n[leaf]\n' + ext.read_text())
            self.command(['openssl', 'ca', '-batch', '-notext', '-config', str(config),
                          '-in', str(csr), '-out', str(self.out / 'core.pem'),
                          '-startdate', '20200101000000Z', '-enddate', '20200102000000Z'])
        else:
            self.command(['openssl', 'x509', '-req', '-in', str(csr), '-CA', str(ca or self.ca),
                          '-CAkey', str(ca_key or self.key), '-set_serial', '123', '-days', days,
                          '-extfile', str(ext), '-out', str(self.out / 'core.pem')])


    def test_foreign_issuer_with_same_subject_is_refused(self):
        self.invoke()
        other_ca, other_key = self.root / 'other.pem', self.root / 'other-key.pem'
        self.make_ca(other_ca, other_key)
        self.replace_core_certificate(ca=other_ca, ca_key=other_key)
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_wrong_identity_is_refused(self):
        self.invoke()
        self.replace_core_certificate(cn='unexpected')
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_missing_client_eku_is_refused(self):
        self.invoke()
        self.replace_core_certificate(eku='serverAuth')
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_expired_certificate_is_refused(self):
        self.invoke()
        self.replace_core_certificate(days='expired')
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_concurrent_run_refuses_without_mutation(self):
        self.invoke()
        before = self.snapshot()
        with (self.out / '.mint.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.invoke('--rotate', ok=False)
        self.assertEqual(before, self.snapshot())

    def test_insecure_key_permissions_are_refused(self):
        self.invoke()
        (self.out / 'core-key.pem').chmod(0o644)
        before = self.snapshot()
        self.invoke(ok=False)
        self.assertEqual(before, self.snapshot())

    def test_wrong_ca_key_cannot_partially_rotate_the_set(self):
        self.invoke()
        other_ca, other_key = self.root / 'other.pem', self.root / 'other-key.pem'
        self.make_ca(other_ca, other_key)
        before = self.snapshot()
        self.invoke('--rotate', '--ca-key', str(other_key), ok=False)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(list(self.out.glob('.previous-*')))
        self.assertFalse((self.out / '.rotation-pending').exists())

    def test_interrupted_rotation_marker_requires_operator_recovery(self):
        self.invoke()
        before = self.snapshot()
        (self.out / '.rotation-pending').write_text('{}')
        self.invoke(ok=False)
        self.invoke('--rotate', ok=False)
        self.assertEqual(before, self.snapshot())

    def test_install_error_restores_the_previous_set(self):
        self.invoke()
        before = self.snapshot()
        path = ROOT / 'ops/federation/standup/peering_leaf_material.py'
        spec = importlib.util.spec_from_file_location('peering_leaf_material', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fingerprint = json.loads(self.agreement.read_text())['parties'][0]['ca_fingerprint']
        args = [str(path), '--out', str(self.out), '--ca-cert', str(self.ca),
                '--ca-key', str(self.key), '--ca-fingerprint', fingerprint, '--rotate']
        for name, cn, san in [
            ('peering-outward', 'fed.xaa.xab.01', 'DNS:fed.xaa.xab.01,IP:169.254.10.0'),
            ('peering-inward', 'fed.xab.xaa.01', 'DNS:fed.xab.xaa.01'),
            ('republisher', 'fed.xaa.xab.republisher.01', 'DNS:fed.xaa.xab.republisher.01'),
            ('core', 'router', 'DNS:router,DNS:core.example.test'),
        ]:
            args += ['--leaf', name, cn, san]
        original_replace = os.replace
        calls = 0

        def interrupted_replace(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('synthetic install failure')
            return original_replace(source, target)

        with unittest.mock.patch('sys.argv', args), unittest.mock.patch.object(module.os, 'replace', interrupted_replace):
            with self.assertRaises(OSError):
                module.main()
        self.assertEqual(before, self.snapshot())

    def test_symlink_is_refused_even_for_rotation(self):
        self.invoke()
        target = self.root / 'external-key'
        shutil.copyfile(self.out / 'core-key.pem', target)
        (self.out / 'core-key.pem').unlink()
        (self.out / 'core-key.pem').symlink_to(target)
        before = target.read_bytes()
        self.invoke('--rotate', ok=False)
        self.assertEqual(target.read_bytes(), before)

    def test_our_ca_is_placed_beside_the_leaves_it_signed(self):
        # The rendered edge half's inward endpoint and the republisher read our
        # CA at <out>/our-ca.pem; phase 8 is what puts it there.
        self.invoke()
        placed = self.out / 'our-ca.pem'
        self.assertTrue(placed.is_file())
        self.assertEqual(placed.read_bytes(), self.ca.read_bytes())
        # The owner's alone: its readers are the driver that owns it and root.
        self.assertEqual(placed.stat().st_mode & 0o777, 0o600)
        before = self.snapshot()
        self.invoke(with_key=False)
        self.assertEqual(before, self.snapshot(), 'a re-run rewrites nothing')

    def test_our_ca_left_wider_by_an_earlier_run_is_narrowed(self):
        self.invoke()
        placed = self.out / 'our-ca.pem'
        placed.chmod(0o644)
        self.invoke(with_key=False)
        self.assertEqual(placed.stat().st_mode & 0o777, 0o600)
        self.assertEqual(placed.read_bytes(), self.ca.read_bytes())

    def test_a_directory_where_our_ca_goes_is_refused_by_name(self):
        # What a container runtime leaves when the edge was started first.
        (self.out / 'our-ca.pem').mkdir(parents=True)
        result = self.invoke(ok=False)
        self.assertIn('our-ca.pem: expected a regular file', result.stdout + result.stderr)


    # --- our CA set (ADR 1242): our-ca.pem follows the set the agreement names for us ---

    def fp_of(self, cert):
        return 'sha256:' + hashlib.sha256(
            subprocess.check_output(['openssl', 'x509', '-in', str(cert), '-outform', 'DER'])).hexdigest()

    def announce(self, next_fp):
        """The agreement v2 naming our next CA, as phase 6 composes it after an announce."""
        ag = json.loads(self.agreement.read_text())
        ag['spec'] = 'federation-agreement/v2'
        ag['parties'][0]['ca_fingerprint_next'] = next_fp
        self.agreement.write_text(json.dumps(ag))

    def next_ca(self):
        cert, key = self.root / 'next-ca.pem', self.root / 'next-ca-key.pem'
        self.make_ca(cert, key)
        return cert, key

    def key_material(self, *roots):
        found = {}
        for root in roots:
            for p in Path(root).rglob('*'):
                if p.is_file() and not p.is_symlink() and b'PRIVATE KEY' in p.read_bytes():
                    found[str(p)] = p.read_bytes()
        return found

    def test_announced_next_ca_is_placed_beside_the_current_in_our_ca_with_no_key(self):
        self.invoke()
        nxt, nxt_key = self.next_ca()
        self.announce(self.fp_of(nxt))
        leaves_before = self.key_material(self.out)
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt))
        result = subprocess.run(self.args, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        placed = self.out / 'our-ca.pem'
        self.assertEqual(placed.read_bytes(), self.ca.read_bytes() + nxt.read_bytes(), 'current first, then next')
        self.assertEqual(placed.stat().st_mode & 0o777, 0o600)
        self.assertIn('[reused]', result.stdout, 'the leaves are unchanged at announce')
        # No CA key is read or written: the only key material under <out> is the
        # leaf keys that were there before, and neither CA key appears anywhere.
        after = self.key_material(self.out)
        self.assertEqual(after, leaves_before)
        for k in (self.key, nxt_key):
            self.assertNotIn(k.read_bytes(), list(after.values()))
        before = self.snapshot()
        subprocess.run(self.args, env=env, capture_output=True, text=True, check=True)
        self.assertEqual(before, self.snapshot(), 'a re-run rewrites nothing')

    def test_an_agreement_naming_our_next_ca_without_its_certificate_is_refused(self):
        self.invoke()
        nxt, _ = self.next_ca()
        self.announce(self.fp_of(nxt))
        before = (self.out / 'our-ca.pem').read_bytes()
        result = subprocess.run(self.args, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('FED_NEXT_CA_CERT', result.stdout + result.stderr)
        self.assertEqual((self.out / 'our-ca.pem').read_bytes(), before)

    def test_a_next_ca_certificate_the_agreement_does_not_name_is_refused(self):
        self.invoke()
        nxt, _ = self.next_ca()
        other = self.root / 'other-ca.pem'
        self.make_ca(other, self.root / 'other-ca-key.pem')
        self.announce(self.fp_of(other))
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt))
        result = subprocess.run(self.args, env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('next CA', result.stdout + result.stderr)
        self.assertEqual((self.out / 'our-ca.pem').read_bytes(), self.ca.read_bytes())

    def test_a_next_ca_file_that_is_not_one_ca_certificate_is_refused(self):
        self.invoke()
        nxt, nxt_key = self.next_ca()
        self.announce(self.fp_of(nxt))
        two = self.root / 'two.pem'
        two.write_bytes(nxt.read_bytes() + self.ca.read_bytes())
        with_key = self.root / 'with-key.pem'
        with_key.write_bytes(nxt.read_bytes() + nxt_key.read_bytes())
        for bad in (two, with_key):
            env = dict(self.env, FED_NEXT_CA_CERT=str(bad))
            result = subprocess.run(self.args, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0, f'{bad.name}: {result.stdout}')
            self.assertEqual((self.out / 'our-ca.pem').read_bytes(), self.ca.read_bytes(), bad.name)

    def test_without_a_next_ca_in_the_agreement_our_ca_is_the_current_alone(self):
        self.invoke()
        nxt, _ = self.next_ca()
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt))
        subprocess.run(self.args, env=env, capture_output=True, text=True, check=True)
        self.assertEqual((self.out / 'our-ca.pem').read_bytes(), self.ca.read_bytes())


    # --- switch (ADR 1242): our leaves re-issued under our next CA -------------------

    def verifies_under(self, leaf, ca):
        return subprocess.run(['openssl', 'verify', '-no-CAfile', '-no-CApath', '-partial_chain',
                               '-trusted', str(ca), str(leaf)], capture_output=True).returncode == 0

    def test_switch_reissues_our_leaves_under_the_next_ca_and_keeps_both_in_our_ca(self):
        self.invoke()
        nxt, nxt_key = self.next_ca()
        self.announce(self.fp_of(nxt))
        leaves = sorted(p.name for p in self.out.glob('*-key.pem'))
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt), FED_CA_SIGNING='next', FED_CA_KEY=str(nxt_key))
        result = subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for leaf in self.out.glob('*.pem'):
            if leaf.name.endswith('-key.pem') or leaf.name == 'our-ca.pem':
                continue
            self.assertTrue(self.verifies_under(leaf, nxt), leaf.name + ' is not issued by the next CA')
            self.assertFalse(self.verifies_under(leaf, self.ca), leaf.name + ' is still issued by the current CA')
        self.assertEqual((self.out / 'our-ca.pem').read_bytes(), self.ca.read_bytes() + nxt.read_bytes())
        # The key came from where the operator keeps it; nothing under <out> holds it.
        self.assertEqual(sorted(p.name for p in self.out.glob('*-key.pem')), leaves)
        for b in self.key_material(self.out).values():
            self.assertNotEqual(b, nxt_key.read_bytes())
            self.assertNotEqual(b, self.key.read_bytes())
        # A later run validates the leaves against the next CA, with no key.
        env.pop('FED_CA_KEY')
        before = self.snapshot()
        result = subprocess.run(self.args, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[reused]', result.stdout)
        self.assertEqual(before, self.snapshot())

    def test_switch_with_the_current_cas_key_is_refused_and_changes_nothing(self):
        self.invoke()
        nxt, _ = self.next_ca()
        self.announce(self.fp_of(nxt))
        before = self.snapshot()
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt), FED_CA_SIGNING='next', FED_CA_KEY=str(self.key))
        result = subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('do not match', result.stdout + result.stderr)
        self.assertEqual(before, self.snapshot())

    def test_signing_with_the_next_ca_needs_the_agreement_to_name_it(self):
        self.invoke()
        nxt, nxt_key = self.next_ca()
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt), FED_CA_SIGNING='next', FED_CA_KEY=str(nxt_key))
        before = self.snapshot()
        result = subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('FED_CA_SIGNING', result.stdout + result.stderr)
        self.assertEqual(before, self.snapshot())


    # --- switch keeps the old pairs until phase 14 passes (ADR 1242, switch --back) ---

    def test_switch_keeps_the_old_pairs_aside_owner_only_and_a_later_run_leaves_them(self):
        self.invoke()
        old = {p.name: p.read_bytes() for p in self.out.glob('*.pem') if p.name != 'our-ca.pem'}
        nxt, nxt_key = self.next_ca()
        self.announce(self.fp_of(nxt))
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt), FED_CA_SIGNING='next', FED_CA_KEY=str(nxt_key))
        subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True, check=True)
        kept = self.out / '.switch-previous'
        self.assertTrue(kept.is_dir(), 'the old pairs are kept aside')
        self.assertEqual(kept.stat().st_mode & 0o777, 0o700)
        self.assertEqual({p.name: p.read_bytes() for p in kept.iterdir()}, old)
        for p in kept.iterdir():
            self.assertEqual(p.stat().st_mode & 0o777, 0o600, p.name)
        for name in old:
            self.assertNotEqual((self.out / name).read_bytes(), old[name], name + ' was not re-issued')
        # A later run (no key) validates the new pairs and leaves the old ones be.
        env.pop('FED_CA_KEY')
        subprocess.run(self.args, env=env, capture_output=True, text=True, check=True)
        self.assertEqual({p.name: p.read_bytes() for p in kept.iterdir()}, old)

    def test_a_resumed_switch_that_mints_again_keeps_the_first_kept_pairs(self):
        # The switch mints, phase 8 does not pass, and the same switch runs
        # again and mints again: the pairs kept at the first mint, issued by
        # the current CA, are still what switch --back puts back.
        self.invoke()
        old = {p.name: p.read_bytes() for p in self.out.glob('*.pem') if p.name != 'our-ca.pem'}
        nxt, nxt_key = self.next_ca()
        self.announce(self.fp_of(nxt))
        env = dict(self.env, FED_NEXT_CA_CERT=str(nxt), FED_CA_SIGNING='next', FED_CA_KEY=str(nxt_key))
        subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True, check=True)
        first = {p.name: p.read_bytes() for p in self.out.glob('*.pem') if p.name != 'our-ca.pem'}
        subprocess.run(self.args + ['--rotate'], env=env, capture_output=True, text=True, check=True)
        kept = self.out / '.switch-previous'
        self.assertEqual({p.name: p.read_bytes() for p in kept.iterdir()}, old)
        self.assertEqual(kept.stat().st_mode & 0o777, 0o700)
        for name in old:
            self.assertNotEqual((self.out / name).read_bytes(), first[name], name + ' was not minted again')
            if not name.endswith('-key.pem'):
                self.assertTrue(self.verifies_under(kept / name, self.ca), name + ' kept is not under the current CA')
        self.assertFalse((self.out / '.rotation-pending').exists())

    def test_a_rotation_that_is_not_a_switch_keeps_no_old_pairs(self):
        self.invoke()
        self.invoke('--rotate')
        self.assertFalse((self.out / '.switch-previous').exists())


if __name__ == '__main__':
    unittest.main()
