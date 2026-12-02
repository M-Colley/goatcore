"""Phase 14's probe identities (docs/design/federation-acceptance.md §2.4).

`mint-peering-leaves.sh --probe <run id>` issues the forged-name and the impersonation
leaf for one acceptance run from our own peering CA; `probe-identities.sh` is the
launcher a side gives phase 14 (FED_PROBE_LAUNCHER_OURS): for each probe it puts the
identity in a private folder on memory-backed storage, hands it to the probe launcher,
and deletes that folder on any exit, checks it is gone and says so.

No live CA and no edge host: the CA is made here, and the probe launcher is a stand-in
that records what it was given.
"""
import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
MINT = HERE / 'mint-peering-leaves.sh'
WRAP = HERE / 'probe-identities.sh'
RUN = 'acc-20261115T190000Z-4242-0a1b2c3d'
TTL = 900

# A probe launcher stand-in: start copies what FED_PL_DIR holds (names and modes) into
# $STUB_LOG, then prints the contract's lines; STUB_START_RC and STUB_START_SLEEP shape it.
STUB = r'''#!/usr/bin/env bash
case "$1" in
  start)
    { echo "dir=$FED_PL_DIR mode=$(stat -c %a "$FED_PL_DIR" 2>/dev/null || stat -f %Lp "$FED_PL_DIR")"
      for f in "$FED_PL_DIR"/*; do
        echo "file=$(basename "$f") mode=$(stat -c %a "$f" 2>/dev/null || stat -f %Lp "$f") sha=$(sha256sum "$f" | cut -c1-64)"
      done; } >> "$STUB_LOG"
    cp "$FED_PL_DIR/$2-cert.pem" "$STUB_SEEN/$2-cert.pem"
    echo "HANDLE=goat-probe-$2-$3"
    [ -z "${STUB_START_SLEEP:-}" ] || sleep "$STUB_START_SLEEP"
    [ "${STUB_START_RC:-0}" = 0 ] || exit "$STUB_START_RC"
    echo "REST=http://192.0.2.10:18600"; echo "ZID=f0123456789abcdef"
    ;;
  stop) echo "stop $2" >> "$STUB_LOG"; echo KEY_DELETED=verified ;;
  alive) echo "alive $2" >> "$STUB_LOG"; exit 1 ;;
esac
'''


def x509(cert, *args):
    return subprocess.run(['openssl', 'x509', '-in', str(cert), '-noout', *args],
                          capture_output=True, text=True, check=True).stdout


def epoch(openssl_date):
    return int(time.mktime(time.strptime(openssl_date.strip(), '%b %d %H:%M:%S %Y GMT'))) - time.timezone


@unittest.skipUnless(shutil.which('openssl'), 'OpenSSL is required')
class ProbeIdentities(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ca = self.root / 'ca.pem'
        self.ca_key = self.root / 'ca-key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-nodes', '-keyout', str(self.ca_key), '-out', str(self.ca), '-days', '365',
                        '-subj', '/CN=Test-CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                        '-addext', 'keyUsage=critical,keyCertSign,cRLSign'],
                       capture_output=True, check=True)
        der = subprocess.check_output(['openssl', 'x509', '-in', str(self.ca), '-outform', 'DER'])
        self.agreement = self.root / 'agreement.json'
        self.agreement.write_text(json.dumps({
            'parties': [{'sovereign_id': 'xaa', 'ca_fingerprint': 'sha256:' + hashlib.sha256(der).hexdigest()},
                        {'sovereign_id': 'xab'}],
            'transport': {'link_subnet': '169.254.10.0/31'},
        }))
        self.probe = self.root / 'probe'
        self.probe.mkdir(mode=0o700)
        self.probe.chmod(0o700)
        self.record = self.root / 'ca-state' / 'issued-certificates.jsonl'
        self.record.parent.mkdir()
        self.tmp = self.root / 'tmp'
        self.tmp.mkdir()
        # Our peering PKI folder: the leaves our CA issued for this peering, and the
        # partner's CA certificate kept beside them.
        self.leaves = self.root / 'our-pki'
        self.leaves.mkdir()
        self.issue(self.leaves, 'peering-outward', 'fed.xaa.xab.01', 'DNS:fed.xaa.xab.01,IP:169.254.10.0')
        self.issue(self.leaves, 'core', 'core.xaa.example', 'DNS:core.xaa.example,DNS:*.mesh.xaa.example,IP:192.0.2.5')
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-nodes', '-keyout', str(self.root / 'partner-ca-key.pem'),
                        '-out', str(self.leaves / 'partner-ca.pem'), '-days', '365', '-subj', '/CN=xab-peering-ca',
                        '-addext', 'subjectAltName=DNS:partner-only.xab.example'],
                       capture_output=True, check=True)

    def issue(self, folder, name, cn, san):
        """A leaf from the test CA, as our peering PKI folder holds one: <name>.pem and <name>-key.pem."""
        key, csr, cert = folder / f'{name}-key.pem', self.root / f'{name}.csr', folder / f'{name}.pem'
        subprocess.run(['openssl', 'req', '-new', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1',
                        '-nodes', '-keyout', str(key), '-out', str(csr), '-subj', '/CN=' + cn],
                       capture_output=True, check=True)
        ext = self.root / f'{name}.ext'
        ext.write_text('subjectAltName=%s\n' % san)
        subprocess.run(['openssl', 'x509', '-req', '-in', str(csr), '-CA', str(self.ca), '-CAkey', str(self.ca_key),
                        '-CAcreateserial', '-out', str(cert), '-days', '30', '-extfile', str(ext)],
                       capture_output=True, check=True)
        key.chmod(0o600)
        return cert

    # --- the minting mode ---------------------------------------------------------------
    def env(self, extra=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith('FED_')}
        e.update({'TMPDIR': str(self.tmp), 'FED_CA_KEY_TMP': str(self.tmp), 'FED_PROBE_TTL': str(TTL),
                  'FED_CORE_CN': 'core.xaa.example'})
        e.update(extra or {})
        return e

    def mint(self, *extra, out=None, env=None, key=True, leaves=True):
        args = ['bash', str(MINT), str(self.agreement), str(out or self.probe), '--as', 'xaa',
                '--ca-cert', str(self.ca), '--probe', RUN, '--issued-record', str(self.record), *extra]
        if key:
            args += ['--ca-key', str(self.ca_key)]
        if leaves and 'impersonate' in extra:
            args += ['--our-leaves', str(self.leaves)]
        return subprocess.run(args, env=self.env(env), capture_output=True, text=True)

    def files(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file())

    def records(self):
        return [json.loads(l) for l in self.record.read_text().splitlines() if l.strip()]

    def mint_kind(self, kind, out=None):
        extra = ['--impersonate-for-run', RUN, '--partner-core-cn', 'router.xab'] if kind == 'impersonate' else []
        return self.mint('--probe-kind', kind, *extra, out=out)

    def test_every_probe_leaf_has_its_name_and_only_the_probe_extensions(self):
        names = {'forged': 'CN=fed.xaa.xab.acceptance-forged.0a1b2c3d', 'impersonate': 'CN=router.xab'}
        for kind in ('forged', 'impersonate'):
            with self.subTest(kind=kind):
                out = self.root / ('probe-' + kind)
                out.mkdir(mode=0o700)
                out.chmod(0o700)
                r = self.mint_kind(kind, out=out)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                cert = out / f'{kind}-cert.pem'
                self.assertIn(names[kind], x509(cert, '-subject', '-nameopt', 'compat'))
                text = x509(cert, '-text')
                bc = text.split('X509v3 Basic Constraints:')[1].split('\n')[1].strip()
                self.assertEqual(bc, 'CA:FALSE')
                self.assertIn('TLS Web Client Authentication', text)
                self.assertNotIn('TLS Web Server Authentication', text)
                eku = text.split('X509v3 Extended Key Usage:')[1].split('\n')[1].strip()
                self.assertEqual(eku, 'TLS Web Client Authentication', 'clientAuth and nothing else')
                ku = text.split('X509v3 Key Usage:')[1].split('\n')[1].strip()
                self.assertEqual(ku, 'Digital Signature')
                san = text.split('X509v3 Subject Alternative Name:')[1].split('\n')[1].strip()
                self.assertIn('URI:urn:goat:acceptance-probe:' + RUN, [x.strip() for x in san.split(',')])
                subprocess.run(['openssl', 'verify', '-CAfile', str(self.ca), '-purpose', 'sslclient', str(cert)],
                               capture_output=True, check=True)
                self.assertNotEqual(subprocess.run(['openssl', 'verify', '-CAfile', str(self.ca), '-purpose',
                                                    'sslserver', str(cert)], capture_output=True).returncode, 0,
                                    'a probe leaf is never a server certificate')

    def test_the_lifetime_is_the_ttl_and_fifteen_minutes_and_starts_a_minute_back(self):
        now = int(time.time())
        r = self.mint('--probe-kind', 'forged')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cert = self.probe / 'forged-cert.pem'
        nb = epoch(x509(cert, '-startdate').split('=', 1)[1])
        na = epoch(x509(cert, '-enddate').split('=', 1)[1])
        self.assertTrue(now - 70 <= nb <= now - 50, (now, nb))
        self.assertTrue(now + TTL + 900 - 10 <= na <= now + TTL + 900 + 10, (now, na))

    def test_the_key_is_private_and_nothing_is_written_outside_the_probe_folder_and_the_record(self):
        before = self.files()
        r = self.mint('--probe-kind', 'forged')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(oct((self.probe / 'forged-key.pem').stat().st_mode & 0o777), '0o600')
        added = sorted(set(self.files()) - set(before))
        self.assertEqual(added, ['ca-state/issued-certificates.jsonl', 'probe/forged-cert.pem', 'probe/forged-key.pem'])
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_no_impersonation_leaf_without_the_flag_naming_this_run(self):
        for extra in ([], ['--impersonate-for-run', 'acc-20261115T180000Z-1-ffffffff'],
                      ['--impersonate-for-run', RUN]):
            with self.subTest(extra=extra):
                r = self.mint('--probe-kind', 'impersonate', '--partner-core-cn', 'router.xab', *extra)
                if extra == ['--impersonate-for-run', RUN]:
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn('CN=router.xab', x509(self.probe / 'impersonate-cert.pem', '-subject',
                                                        '-nameopt', 'compat'))
                else:
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn('needs --impersonate-for-run ' + RUN, r.stderr)
                    self.assertEqual(list(self.probe.iterdir()), [])
                    self.assertFalse(self.record.exists())

    def test_the_partner_core_name_is_never_defaulted(self):
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('--partner-core-cn', r.stderr)
        self.assertEqual(list(self.probe.iterdir()), [])

    def test_a_name_in_our_prefix_or_the_flag_without_the_impersonation_kind_is_refused(self):
        r = self.mint('--probe-kind', 'forged', '--impersonate-for-run', RUN)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('only for --probe-kind impersonate', r.stderr)
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN,
                      '--partner-core-cn', 'fed.xaa.xab.01')
        self.assertEqual(r.returncode, 2, 'the impersonation leaf names the partner, never one of ours')
        self.assertIn('our own prefix', r.stderr)
        self.assertEqual(list(self.probe.iterdir()), [])

    def refused_impersonating(self, name, env=None, leaves=True):
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn', name,
                      env=env, leaves=leaves)
        self.assertEqual(r.returncode, 2, '%s: %s' % (name, r.stdout + r.stderr))
        self.assertEqual(list(self.probe.iterdir()), [], name)
        self.assertFalse(self.record.exists(), name)
        return r.stderr

    def test_the_impersonation_leaf_never_carries_a_name_our_ca_gave_out(self):
        # Our core's name defaults to the same value on both sides; the inward leaf carries
        # the partner's prefix but is issued by our CA; the leaves in our PKI folder, by CN,
        # DNS name or wildcard, in any case and with a trailing dot.
        for name in ('core.xaa.example', 'CORE.XAA.EXAMPLE', 'fed.xab.xaa.01', 'fed.xaa.xab.republisher.01',
                     'Core.Xaa.Example.', 'node7.mesh.xaa.example', 'partner-only.xab.example', 'xab-peering-ca'):
            with self.subTest(name=name):
                self.assertIn('our CA', self.refused_impersonating(name))
        # a configured core name and every DNS name of the core's SAN list
        self.refused_impersonating('router.xab', env={'FED_CORE_CN': 'router.xab'})
        self.refused_impersonating('router.xab', env={'FED_CORE_SAN': '192.0.2.7,router.xab'})
        # a deeper name is not covered by a one-label wildcard, and a name on no certificate there is the partner's
        for name in ('a.node7.mesh.xaa.example', 'router.xab'):
            with self.subTest(name=name):
                r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn', name,
                              out=self.fresh_probe())
                self.assertEqual(r.returncode, 0, '%s: %s' % (name, r.stdout + r.stderr))

    def fresh_probe(self):
        d = Path(tempfile.mkdtemp(dir=self.root))
        d.chmod(0o700)
        return d

    def test_the_impersonation_leaf_needs_our_pki_folder_and_reads_all_of_it(self):
        self.assertIn('--our-leaves', self.refused_impersonating('router.xab', leaves=False))
        (self.leaves / 'broken.pem').write_text('-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n')
        self.assertIn('broken.pem', self.refused_impersonating('router.xab'))

    def test_our_core_name_is_never_defaulted_for_an_impersonation_leaf(self):
        self.assertIn('FED_CORE_CN', self.refused_impersonating('router.xab', env={'FED_CORE_CN': ''}))

    def test_the_subjects_our_core_admits_by_name_are_refused(self):
        # every literal subject of the core's ACL template, its templated suffixes, and the operator's list
        for name in ('goat-zenoh-router', 'operator-trial-peer', 'audit-subscriber', 'acme-trial-peer',
                     'w1.unassigned', 'founder.xaa.example'):
            with self.subTest(name=name):
                self.assertIn('our', self.refused_impersonating(
                    name, env={'FED_PROBE_OUR_NAMES': 'founder.xaa.example,other.xaa.example'}))

    def scan_refuses(self, place, name='router.xab'):
        """A folder holding our leaf named `name` only in `place` (a callable writing it) refuses `name`."""
        folder = self.root / ('scan-' + str(len(list(self.root.glob('scan-*')))))
        folder.mkdir()
        shutil.copy(self.leaves / 'peering-outward.pem', folder / 'peering-outward.pem')
        place(folder, self.issue(self.root, 'hidden-' + folder.name, name, 'DNS:' + name))
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn', name,
                      '--our-leaves', str(folder), leaves=False, out=self.fresh_probe())
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        return r.stderr

    def test_every_certificate_in_the_folder_is_read(self):
        der = lambda src: subprocess.check_output(['openssl', 'x509', '-in', str(src), '-outform', 'DER'])
        cases = {
            'a .crt file': lambda f, c: shutil.copy(c, f / 'core.crt'),
            'an upper-case name': lambda f, c: shutil.copy(c, f / 'CORE.PEM'),
            'a DER file': lambda f, c: (f / 'core.der').write_bytes(der(c)),
            'a key and its certificate in one file': lambda f, c: (f / 'core-bundle.pem').write_text(
                (self.root / ('hidden-' + f.name + '-key.pem')).read_text() + c.read_text()),
            'the second certificate of a bundle': lambda f, c: (f / 'chain.pem').write_text(
                (self.leaves / 'partner-ca.pem').read_text() + c.read_text()),
            'a subfolder (a rotation\'s previous leaves)': lambda f, c: (
                (f / '.rotation-pending' / 'previous').mkdir(parents=True),
                shutil.copy(c, f / '.rotation-pending' / 'previous' / 'core.pem')),
        }
        for what, place in cases.items():
            with self.subTest(what):
                self.assertIn('our CA', self.scan_refuses(place))

    def test_a_folder_with_no_certificate_is_not_our_pki_folder(self):
        for files in ({}, {'journal.json': '{}'}):
            with self.subTest(files=sorted(files)):
                folder = Path(tempfile.mkdtemp(dir=self.root))
                for n, t in files.items():
                    (folder / n).write_text(t)
                r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN,
                              '--partner-core-cn', 'router.xab', '--our-leaves', str(folder), leaves=False)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn('no certificate', r.stderr)
                self.assertEqual(list(self.probe.iterdir()), [])

    def test_a_value_with_a_newline_never_reaches_the_ca_config(self):
        # A line break in the run id or a name would add lines to the signing config.
        bad_run = RUN + '\nbasicConstraints = critical,CA:TRUE'
        for args in (['--probe-kind', 'forged'],
                     ['--probe-kind', 'impersonate', '--impersonate-for-run', RUN,
                      '--partner-core-cn', 'router.xab\nkeyUsage = keyCertSign']):
            with self.subTest(args=args):
                run = bad_run if args[1] == 'forged' else RUN
                cmd = ['bash', str(MINT), str(self.agreement), str(self.probe), '--as', 'xaa', '--ca-cert', str(self.ca),
                       '--ca-key', str(self.ca_key), '--probe', run, '--issued-record', str(self.record), *args]
                if 'impersonate' in args:
                    cmd += ['--our-leaves', str(self.leaves)]
                r = subprocess.run(cmd, env=self.env(), capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(list(self.probe.iterdir()), [])
                self.assertFalse(self.record.exists())
        helper = HERE / 'probe_leaf_material.py'
        for run, cn in ((bad_run, 'fed.xaa.xab.acceptance-forged.1'), (RUN, 'router.xab\nkeyUsage = keyCertSign'),
                        (RUN, 'router.xab\n')):
            with self.subTest(run=run, cn=cn):
                r = subprocess.run(['python3', str(helper), '--out', str(self.probe), '--ca-cert', str(self.ca),
                                    '--ca-key', str(self.ca_key), '--run', run, '--kind', 'forged', '--cn', cn,
                                    '--ttl', '900', '--issued-record', str(self.record)],
                                   env=self.env(), capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(list(self.probe.iterdir()), [])
                self.assertFalse(self.record.exists())

    def test_names_our_core_admits_beyond_its_template_literals_are_refused(self):
        gv = self.root / 'group_vars.yml'
        gv.write_text('zenoh_founder_cn: founder2.xaa.example\n'
                      'zenoh_sovereign_peerings:\n  - {sovereign: xac, cn: peer-c.example, republisher_cn: rp-c.example}\n'
                      'zenoh_release_writers: {writer7: [release/all]}\n'
                      'zenoh_active_slot_anchors: [slot-anchor-1]\n'
                      'zenoh_universal_read_cns: [reader-one.example]\n'
                      'zenoh_fabric_wide_read: [{cn: wide-reader.example, owner: ops, reason: test}]\n'
                      'zenoh_seed_vendors: [acme]\n')
        env = {'FED_PROBE_GROUP_VARS': str(gv)}
        for name in ('fed.xac.xaa.01', 'FED.XAA.other', 'Fed.Xab.Xaa.02', '0123456789abcdef0123456789abcdef',
                     '01234567-89ab-cdef-0123-456789abcdef', 'founder2.xaa.example', 'peer-c.example', 'rp-c.example',
                     'writer7', 'slot-anchor-1', 'reader-one.example', 'wide-reader.example', 'acme'):
            with self.subTest(name=name):
                self.refused_impersonating(name, env=env)
        gv.write_text('zenoh_founder_cn: "{{ goatnet_name }}-founder"\n')
        self.assertIn('template', self.refused_impersonating('router.xab', env=env))
        gv.write_text('zenoh_founder_cn: [unterminated\n')
        self.assertIn('group_vars', self.refused_impersonating('router.xab', env=env))

    def test_every_subject_name_in_our_rendered_core_config_is_refused(self):
        cfg = self.root / 'config.json5'
        cfg.write_text('{ access_control: { subjects: [\n'
                       '  { id: "x", cert_common_names: ["only-on-core.example", "Other.Example"] },\n'
                       '  // { id: "commented", cert_common_names: ["commented.example"] },\n'
                       '] } }\n')
        env = {'FED_PROBE_CORE_CONFIG': str(cfg)}
        for name in ('only-on-core.example', 'other.example'):
            with self.subTest(name=name):
                self.refused_impersonating(name, env=env)
        good = cfg.read_text()
        cfg.write_text('{ no subjects here }\n')
        self.assertIn('cert_common_names', self.refused_impersonating('router.xab', env=env))
        cfg.write_text(good)
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn', 'router.xab',
                      env=env, out=self.fresh_probe())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_folder_scan_follows_links_and_reads_every_certificate_form(self):
        outside = self.root / 'outside'
        outside.mkdir()
        cases = {
            'a link to a leaf': lambda f, c: os.symlink(c, f / 'core.pem'),
            'a linked folder': lambda f, c: (shutil.copy(c, outside / 'core.pem'), os.symlink(outside, f / 'linked')),
            'a TRUSTED CERTIFICATE block': lambda f, c: (f / 'core-trusted.pem').write_bytes(subprocess.check_output(
                ['openssl', 'x509', '-in', str(c), '-trustout', '-addtrust', 'clientAuth'])),
            'DER with no suffix': lambda f, c: (f / 'core-cert').write_bytes(subprocess.check_output(
                ['openssl', 'x509', '-in', str(c), '-outform', 'DER'])),
        }
        for what, place in cases.items():
            with self.subTest(what):
                for p in outside.iterdir():
                    p.unlink()
                # a link out of the folder is refused outright; the rest are read and refused as ours
                self.assertIn('out of the folder' if 'link' in what else 'our CA', self.scan_refuses(place))

    def test_a_probe_folder_name_with_a_control_character_issues_nothing(self):
        bad = self.root / 'probe\nbasicConstraints = critical,CA:TRUE'
        bad.mkdir(mode=0o700)
        bad.chmod(0o700)
        r = self.mint('--probe-kind', 'forged', out=bad)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(list(bad.iterdir()), [])
        self.assertFalse(self.record.exists())

    def test_the_folder_scan_refuses_what_it_cannot_read_safely(self):
        outside = self.root / 'elsewhere.pem'
        shutil.copy(self.leaves / 'peering-outward.pem', outside)
        cases = {
            'a link out of the folder': lambda f: os.symlink(outside, f / 'linked.pem'),
            'a file too large for a PKI folder': lambda f: (f / 'huge.bin').write_bytes(b'\0' * (2 * 1024 * 1024)),
            'a PKCS#7 bundle': lambda f: (f / 'chain.p7b').write_bytes(subprocess.check_output(
                ['openssl', 'crl2pkcs7', '-nocrl', '-certfile', str(self.leaves / 'peering-outward.pem')])),
            'a PKCS#12 file': lambda f: (f / 'bundle.p12').write_bytes(b'0\x82'),
            'a CMS-labelled block': lambda f: (f / 'chain.pem').write_bytes(subprocess.check_output(
                ['openssl', 'crl2pkcs7', '-nocrl', '-certfile', str(self.leaves / 'peering-outward.pem')]).replace(
                b'PKCS7', b'CMS')),
            'a DER PKCS#7 with no suffix': lambda f: (f / 'chain').write_bytes(subprocess.check_output(
                ['openssl', 'crl2pkcs7', '-nocrl', '-outform', 'DER', '-certfile', str(self.leaves / 'peering-outward.pem')])),
        }
        for what, place in cases.items():
            with self.subTest(what):
                folder = Path(tempfile.mkdtemp(dir=self.root))
                shutil.copy(self.leaves / 'peering-outward.pem', folder / 'peering-outward.pem')
                place(folder)
                r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn',
                              'router.xab', '--our-leaves', str(folder), leaves=False, out=self.fresh_probe())
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_a_party_id_that_is_not_an_id_issues_nothing(self):
        for bad in ('xab,DNS:goat-zenoh-router,DNS:z', 'xab/CN=goat-zenoh-router', 'XAB', 'x'):
            with self.subTest(bad=bad):
                ag = json.loads(self.agreement.read_text())
                ag['parties'][1]['sovereign_id'] = bad
                self.agreement.write_text(json.dumps(ag))
                r = self.mint('--probe-kind', 'forged', out=self.fresh_probe())
                self.assertNotEqual(r.returncode, 0, bad)
                self.assertFalse(self.record.exists(), bad)

    def test_each_leaf_is_recorded_with_its_run_and_certificate_facts_only(self):
        self.assertEqual(self.mint('--probe-kind', 'forged').returncode, 0)
        second = self.root / 'probe2'
        second.mkdir(mode=0o700)
        second.chmod(0o700)
        r = self.mint('--probe-kind', 'impersonate', '--impersonate-for-run', RUN, '--partner-core-cn', 'router.xab',
                      out=second)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        recs = self.records()
        self.assertEqual([x['kind'] for x in recs], ['forged', 'impersonate'])
        for rec, kind, folder in zip(recs, ('forged', 'impersonate'), (self.probe, second)):
            cert = folder / f'{kind}-cert.pem'
            der = subprocess.check_output(['openssl', 'x509', '-in', str(cert), '-outform', 'DER'])
            self.assertEqual(rec['sha256'], hashlib.sha256(der).hexdigest())
            self.assertEqual(rec['serial'].lower(), x509(cert, '-serial').split('=', 1)[1].strip().lower())
            self.assertEqual(rec['run'], RUN)
            self.assertEqual(rec['not_after'], epoch(x509(cert, '-enddate').split('=', 1)[1]))
            self.assertEqual(set(rec), {'run', 'kind', 'cn', 'serial', 'sha256', 'not_before', 'not_after',
                                        'issued_at', 'issuer_sha256'})
        self.assertEqual(recs[1]['cn'], 'router.xab')
        self.assertNotIn('PRIVATE', self.record.read_text())

    def test_a_probe_leaf_never_reaches_a_trust_file(self):
        leaves = self.root / 'leaves'
        r = subprocess.run(['bash', str(MINT), str(self.agreement), str(leaves), '--as', 'xaa', '--ca-cert',
                            str(self.ca), '--ca-key', str(self.ca_key), '--core-san', 'core.example.test'],
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = {p: p.read_bytes() for p in leaves.rglob('*') if p.is_file()}
        ca_before = self.ca.read_bytes()
        probes = []
        for kind in ('forged', 'impersonate'):
            out = self.root / ('probe-' + kind)
            out.mkdir(mode=0o700)
            out.chmod(0o700)
            self.assertEqual(self.mint_kind(kind, out=out).returncode, 0)
            pem = (out / f'{kind}-cert.pem').read_text()
            der = subprocess.check_output(['openssl', 'x509', '-in', str(out / f'{kind}-cert.pem'), '-outform', 'DER'])
            probes.append((kind, ''.join(pem.strip().splitlines()[1:-1]), der))
        # The folder of leaves and trust files (our-ca.pem, the leaves) and the CA certificate are
        # byte for byte as they were, and no file there holds a probe leaf, as PEM or DER.
        self.assertEqual({p: p.read_bytes() for p in leaves.rglob('*') if p.is_file()}, before)
        self.assertEqual(self.ca.read_bytes(), ca_before)
        for p in list(leaves.rglob('*')) + [self.ca]:
            if p.is_file():
                body = p.read_bytes()
                flat = b''.join(body.split())
                for kind, b64, der in probes:
                    self.assertNotIn(b64.encode(), flat, (kind, p))
                    self.assertNotIn(der, body, (kind, p))
        # and the probe mode refuses to write into a folder of leaves (or any folder not empty)
        for kind in ('forged', 'impersonate'):
            r = self.mint_kind(kind, out=leaves)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual({p: p.read_bytes() for p in leaves.rglob('*') if p.is_file()}, before)

    def test_the_probe_folder_must_be_private(self):
        self.probe.chmod(0o755)
        r = self.mint('--probe-kind', 'forged')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('0700', r.stderr)
        self.assertEqual(list(self.probe.iterdir()), [])

    def test_without_a_record_or_a_ca_key_nothing_is_issued(self):
        r = subprocess.run(['bash', str(MINT), str(self.agreement), str(self.probe), '--as', 'xaa', '--ca-cert',
                            str(self.ca), '--ca-key', str(self.ca_key), '--probe', RUN, '--probe-kind', 'forged'],
                           env=self.env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('--issued-record', r.stderr)
        r = self.mint('--probe-kind', 'forged', key=False)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(list(self.probe.iterdir()), [])

    # --- the wrapper phase 14 calls --------------------------------------------------------
    def wrapper_env(self, extra=None):
        bin_dir = self.root / 'bin'
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / 'launcher'
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.seen = self.root / 'seen'
        self.seen.mkdir(exist_ok=True)
        self.log = self.root / 'stub.log'
        pki = self.root / 'pki'
        pki.mkdir(exist_ok=True)
        if not (pki / 'peering-outward.pem').exists():
            self.issue(pki, 'peering-outward', 'fed.xaa.xab.01', 'DNS:fed.xaa.xab.01')
            self.pki_before = {p.name: p.read_bytes() for p in pki.iterdir()}
        far = self.root / 'far-ca.pem'
        far.write_text('FAR CA\n')
        if not getattr(self, 'shm', None):
            # The driver copy goes only to memory-backed storage, which the wrapper checks on Linux.
            base = '/dev/shm' if platform.system() == 'Linux' and os.path.isdir('/dev/shm') else None
            self.shm = Path(tempfile.mkdtemp(prefix='probe-test-', dir=base))
            self.addCleanup(shutil.rmtree, self.shm, True)
        e = self.env({'FED_CA_KEY_TMP': str(self.shm), 'FED_PROBE_PL': str(stub), 'FED_PROBE_AGREEMENT': str(self.agreement),
                      'FED_PROBE_AS': 'xaa', 'FED_PROBE_PKI': str(pki), 'FED_PROBE_FAR_CA': str(far),
                      'FED_PROBE_ISSUED_RECORD': str(self.record), 'FED_PROBE_PARTNER_CORE_CN': 'router.xab',
                      'FED_CA_CERT': str(self.ca), 'FED_CA_KEY': str(self.ca_key),
                      'STUB_LOG': str(self.log), 'STUB_SEEN': str(self.seen)})
        e.update(extra or {})
        return e

    def wrap(self, *args, env=None):
        return subprocess.run(['bash', str(WRAP), *args], env=self.wrapper_env(env), capture_output=True, text=True)

    def assert_driver_copy_gone(self, out):
        self.assertEqual(list(self.shm.iterdir()), [], 'the driver copy of the probe identity is still there')
        self.assertEqual([l for l in out.splitlines() if l.startswith('KEY_DELETED_DRIVER=')],
                         ['KEY_DELETED_DRIVER=verified'], out)

    def test_agreed_uses_the_outward_leaf_in_a_private_folder_deleted_after_start(self):
        r = self.wrap('start', 'agreed', RUN, str(int(time.time()) + 60))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('HANDLE=goat-probe-agreed-' + RUN, r.stdout)
        self.assertIn('REST=http://192.0.2.10:18600', r.stdout)
        log = self.log.read_text()
        self.assertIn('dir=%s/' % self.shm, log)
        self.assertIn('mode=700', log.splitlines()[0])
        self.assertIn('file=agreed-key.pem mode=600', log)
        self.assertIn('file=far-ca.pem', log)
        self.assertEqual((self.seen / 'agreed-cert.pem').read_bytes(), self.pki_before['peering-outward.pem'])
        self.assert_driver_copy_gone(r.stdout)
        self.assertTrue((self.root / 'pki' / 'peering-outward-key.pem').exists(), 'the live outward key stays')

    def test_forged_and_impersonate_are_minted_for_the_run_and_their_driver_copies_deleted(self):
        for kind in ('forged', 'impersonate'):
            with self.subTest(kind=kind):
                r = self.wrap('start', kind, RUN, str(int(time.time()) + 60))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn('file=%s-key.pem mode=600' % kind, self.log.read_text())
                subj = x509(self.seen / f'{kind}-cert.pem', '-subject', '-nameopt', 'compat')
                self.assertIn('router.xab' if kind == 'impersonate' else 'acceptance-forged', subj)
                self.assert_driver_copy_gone(r.stdout)
        self.assertEqual([x['kind'] for x in self.records()], ['forged', 'impersonate'])
        # the trust material the wrapper reads (our PKI folder, the partner's CA) is unchanged
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / 'pki').iterdir()}, self.pki_before)
        self.assertEqual((self.root / 'far-ca.pem').read_text(), 'FAR CA\n')

    def test_a_start_that_fails_still_deletes_the_driver_copy(self):
        r = self.wrap('start', 'forged', RUN, str(int(time.time()) + 60), env={'STUB_START_RC': '1'})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assert_driver_copy_gone(r.stdout)

    def test_an_interrupted_start_deletes_the_driver_copy(self):
        p = subprocess.Popen(['bash', str(WRAP), 'start', 'forged', RUN, str(int(time.time()) + 60)],
                             env=self.wrapper_env({'STUB_START_SLEEP': '30'}), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            if self.log.exists() and 'file=forged-key.pem' in self.log.read_text():
                break
            time.sleep(0.1)
        self.assertEqual(len(list(self.shm.iterdir())), 1, 'the copy exists while the start runs')
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 143, out + err)
        self.assert_driver_copy_gone(out)

    def test_a_copy_that_could_not_be_deleted_is_reported_and_the_start_fails(self):
        bin_dir = self.root / 'rmbin'
        bin_dir.mkdir()
        (bin_dir / 'rm').write_text('#!/bin/sh\nfor a; do case "$a" in *goat-probe-ids.*) exit 0 ;; esac; done\n'
                                    'exec /bin/rm "$@"\n')
        (bin_dir / 'rm').chmod(0o755)
        r = self.wrap('start', 'agreed', RUN, str(int(time.time()) + 60),
                      env={'PATH': f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('KEY_DELETED_DRIVER=failed', r.stdout)
        self.assertIn('HANDLE=', r.stdout, 'the handle still reaches the caller, so the probe is stopped')

    def test_a_folder_not_on_memory_backed_storage_is_refused(self):
        r = self.wrap('start', 'agreed', RUN, str(int(time.time()) + 60),
                      env={'FED_CA_KEY_TMP': '', 'FED_PROBE_SHM': str(self.root / 'no-such-shm')})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('memory-backed', r.stderr)
        self.assertFalse(self.log.exists(), 'the launcher was not called')

    @unittest.skipUnless(platform.system() == 'Linux', 'the storage type is checked on Linux')
    def test_a_disk_folder_is_refused_for_the_driver_copy(self):
        disk = self.root / 'on-disk'
        disk.mkdir()
        for env in ({'FED_CA_KEY_TMP': str(disk)}, {'FED_CA_KEY_TMP': '', 'FED_PROBE_SHM': str(disk)}):
            with self.subTest(env=env):
                r = self.wrap('start', 'agreed', RUN, str(int(time.time()) + 60), env=env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn('memory-backed', r.stderr)
                self.assertEqual(list(disk.iterdir()), [])

    def test_a_copy_left_by_a_killed_run_is_swept_and_a_live_one_kept(self):
        self.wrapper_env()
        dead = subprocess.Popen(['true']); dead.wait()
        stale = self.shm / ('goat-probe-ids.%d.AbCdEf' % dead.pid)
        live = self.shm / ('goat-probe-ids.%d.GhIjKl' % os.getpid())
        young = self.shm / ('goat-probe-ids.%d.MnOpQr' % dead.pid)
        for d in (stale, live, young):
            d.mkdir(mode=0o700)
            (d / 'forged-key.pem').write_text('KEY\n')
        old = time.time() - 2 * 3600
        for d in (stale, live):
            os.utime(d, (old, old))
        r = self.wrap('start', 'agreed', RUN, str(int(time.time()) + 60))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(stale.exists(), 'a killed run\'s copy is swept')
        self.assertTrue(live.exists(), 'a running wrapper\'s copy is kept')
        self.assertTrue(young.exists(), 'a recent copy is kept: its run may be live in another process namespace')
        shutil.rmtree(live)
        shutil.rmtree(young)

    def test_impersonate_needs_our_pki_folder(self):
        r = self.wrap('start', 'impersonate', RUN, str(int(time.time()) + 60), env={'FED_PROBE_PKI': ''})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('FED_PROBE_PKI', r.stderr)

    def test_stop_and_alive_pass_through(self):
        r = self.wrap('stop', 'goat-probe-forged-x')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'KEY_DELETED=verified'))
        r = self.wrap('alive', 'goat-probe-forged-x')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.log.read_text().split('\n')[:2], ['stop goat-probe-forged-x', 'alive goat-probe-forged-x'])

    def test_a_missing_setting_is_refused_by_name(self):
        for var, kind in (('FED_PROBE_AGREEMENT', 'forged'), ('FED_PROBE_PKI', 'agreed'), ('FED_PROBE_FAR_CA', 'forged'),
                          ('FED_PROBE_ISSUED_RECORD', 'forged')):
            with self.subTest(var=var):
                r = self.wrap('start', kind, RUN, str(int(time.time()) + 60), env={var: ''})
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(var, r.stderr)
        r = self.wrap('start', 'impersonate', RUN, str(int(time.time()) + 60), env={'FED_PROBE_PARTNER_CORE_CN': ''})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('FED_PROBE_PARTNER_CORE_CN', r.stderr)
        self.assertEqual(list(self.shm.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
