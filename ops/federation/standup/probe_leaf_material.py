#!/usr/bin/env python3
"""Issue one acceptance-probe leaf for one run (mint-peering-leaves.sh --probe).

The leaf is a client certificate from our own peering CA that phase 14's forged-name
or impersonation probe holds (docs/design/federation-acceptance.md §2.4):
CA:FALSE, clientAuth only, digitalSignature only, a SAN URI
urn:goat:acceptance-probe:<run id> beside its DNS name, valid from a minute back to
the probe TTL plus 15 minutes. Nothing checks revocation on the federation path,
so that lifetime is the only control.

It writes <kind>-key.pem (0600) and <kind>-cert.pem into the probe folder, which
must be an empty directory of mode 0700 owned by this user, and appends one line to
the CA's issued-certificates record: run, kind, CN, serial, SHA-256, notBefore,
notAfter, when issued, and the issuer's SHA-256. The record holds certificate facts
only. Its working files (the request, the signing database) live in a private
folder inside the probe folder and are removed before it returns.
"""
import argparse
import calendar
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time

MARGIN = 15 * 60
SKEW = 60


def openssl(*args, cwd=None):
    r = subprocess.run(['openssl', *map(str, args)], capture_output=True, cwd=cwd)
    if r.returncode != 0:
        raise SystemExit('[✗] openssl %s failed: %s' % (args[0], r.stderr.decode(errors='replace').strip()[:300]))
    return r.stdout


def utc(t):
    return time.strftime('%y%m%d%H%M%SZ', time.gmtime(t))


def x509_epoch(cert, which):
    out = openssl('x509', '-in', cert, '-noout', '-' + which).decode().split('=', 1)[1].strip()
    return calendar.timegm(time.strptime(out, '%b %d %H:%M:%S %Y GMT'))


def check_folder(out):
    st = os.lstat(out)
    if not stat.S_ISDIR(st.st_mode):
        return '%s is not a directory' % out
    if st.st_uid != os.getuid():
        return '%s is not owned by this user' % out
    if stat.S_IMODE(st.st_mode) != 0o700:
        return '%s has mode %o; a probe folder is 0700' % (out, stat.S_IMODE(st.st_mode))
    if any(Path(out).iterdir()):
        return '%s is not empty; a probe folder holds this run\'s probe identities and nothing else' % out
    return ''


HOSTNAME = re.compile(r'^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$')
RUN_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,79}')
PEM_BLOCK = re.compile(rb'-----BEGIN ([A-Z0-9 ]+)-----\r?\n(.*?)-----END \1-----', re.S)
CERT_SUFFIXES = ('.pem', '.crt', '.cer', '.der')


def _dns_name(name):
    """A name as TLS compares it: case-insensitive, without a trailing dot."""
    return name.strip().rstrip('.').lower()


def _covers(issued, name):
    """Whether an issued DNS name, possibly a one-label wildcard (*.x.y), names `name`."""
    if issued.startswith('*.'):
        head, _, rest = name.partition('.')
        return bool(head) and rest == issued[2:]
    return issued == name


def _cert_names(data, form):
    """(CN and DNS names of one certificate given as PEM text or DER bytes, problem)."""
    r = subprocess.run(['openssl', 'x509', '-inform', form, '-noout', '-subject', '-nameopt', 'RFC2253',
                        '-ext', 'subjectAltName'], input=data, capture_output=True)
    if r.returncode != 0:
        return set(), 'cannot be read as a certificate'
    names = set()
    for line in r.stdout.decode(errors='replace').splitlines():
        line = line.strip()
        if line.startswith('subject='):
            for rdn in line[len('subject='):].split(','):
                if rdn.strip().upper().startswith('CN='):
                    names.add(_dns_name(rdn.strip()[3:]))
        for entry in line.split(','):
            entry = entry.strip()
            if entry.startswith('DNS:'):
                names.add(_dns_name(entry[4:]))
    return names, ''


MAX_FILE = 1024 * 1024
UNREAD_SUFFIXES = ('.p7b', '.p7c', '.p12', '.pfx')


def _files(root):
    """(every regular file under `root`, problem). Links are followed only inside the
    folder, each real path once (a link loop ends there); a link out of it, a file over
    MAX_FILE and anything that is neither a file nor a folder are problems."""
    top = Path(root).resolve(strict=True)
    seen_dirs, out = set(), []
    stack = [Path(root)]
    while stack:
        d = stack.pop()
        real = d.resolve(strict=True)
        if real in seen_dirs:
            continue
        seen_dirs.add(real)
        for f in sorted(d.iterdir()):
            try:
                target = f.resolve(strict=True)
            except OSError:
                return out, '%s is a link that leads nowhere' % f
            if target != top and top not in target.parents:
                return out, '%s leads out of the folder (%s)' % (f, target)
            if target.is_dir():
                stack.append(f)
            elif target.is_file():
                if target.stat().st_size > MAX_FILE:
                    return out, '%s is larger than a PKI file (%d bytes)' % (f, target.stat().st_size)
                out.append(f)
            else:
                return out, '%s is neither a file nor a folder' % f
    return out, ''


def our_issued_names(folder):
    """Every CN and DNS name of every certificate anywhere under `folder`, and a problem.

    Every regular file is read, links followed: each PEM block whose label names a
    certificate (CERTIFICATE, X509 CERTIFICATE, TRUSTED CERTIFICATE; a bundle's later
    ones and one beside its key included), and any other file that openssl reads as a
    DER certificate, whatever its name. A PEM certificate block that cannot be read is
    a problem, and so is a folder holding no certificate at all. Who issued a
    certificate is not asked: every name on one is refused, which can only refuse more."""
    names, seen = set(), 0
    root = Path(folder)
    files, problem = _files(root)
    if problem:
        return names, problem
    for f in files:
        if f.suffix.lower() in UNREAD_SUFFIXES:
            return names, '%s is a PKCS#7 or PKCS#12 bundle, which the guard does not read; keep certificates as PEM' % f
        data = f.read_bytes()
        blocks = list(PEM_BLOCK.finditer(data))
        if blocks:
            for m in blocks:
                label = m.group(1)
                if label.startswith(b'PKCS7') or label.startswith(b'CMS') or label == b'PKCS12':
                    return names, '%s holds a %s block, which the guard does not read; keep certificates as PEM' % (f, label.decode())
                if b'CERTIFICATE' not in label or b'REQUEST' in label:
                    continue
                got, problem = _cert_names(m.group(0) + b'\n', 'PEM')
                if problem:
                    return names, '%s holds a certificate that %s' % (f, problem)
                names |= got
                seen += 1
        else:
            got, problem = _cert_names(data, 'DER')
            if not problem:
                names |= got
                seen += 1
            elif f.suffix.lower() in CERT_SUFFIXES:
                return names, '%s %s' % (f, problem)
            elif subprocess.run(['openssl', 'pkcs7', '-inform', 'DER', '-print_certs', '-noout'],
                                input=data, capture_output=True).returncode == 0:
                return names, '%s is a PKCS#7 bundle, which the guard does not read; keep certificates as PEM' % f
    if not seen:
        return names, '%s holds no certificate: it is not our peering PKI folder' % folder
    return names, ''


def group_vars_names(paths):
    """Names our core admits that only the deployment's group_vars hold: the founder's,
    each sovereign peering's cn and republisher_cn, the release writers, the active slot
    anchors, the universal and fabric-wide read lists and the seed vendors. A file that
    cannot be read is a problem."""
    import yaml
    names = set()
    for p in [x for x in paths if x]:
        try:
            doc = yaml.safe_load(Path(p).read_text()) or {}
        except (OSError, yaml.YAMLError) as e:
            return names, 'cannot read the group_vars file %s: %s' % (p, str(e).splitlines()[0])
        if not isinstance(doc, dict):
            return names, 'the group_vars file %s is not a mapping' % p
        keys = ('zenoh_founder_cn', 'zenoh_sovereign_peerings', 'zenoh_release_writers', 'zenoh_active_slot_anchors',
                'zenoh_universal_read_cns', 'zenoh_fabric_wide_read', 'zenoh_seed_vendors')
        if any('{{' in json.dumps(doc.get(k), default=str) or '{%' in json.dumps(doc.get(k), default=str) for k in keys):
            return names, ('the group_vars file %s sets a name with a template expression, which the guard cannot '
                           'resolve; list the rendered names in FED_PROBE_OUR_NAMES and a file without the expression' % p)
        if doc.get('zenoh_founder_cn'):
            names.add(_dns_name(str(doc['zenoh_founder_cn'])))
        for peer in doc.get('zenoh_sovereign_peerings') or []:
            if isinstance(peer, dict):
                for k in ('cn', 'republisher_cn'):
                    if peer.get(k):
                        names.add(_dns_name(str(peer[k])))
        for w in (doc.get('zenoh_release_writers') or {}):
            names.add(_dns_name(str(w)))
        for a in doc.get('zenoh_active_slot_anchors') or []:
            names.add(_dns_name(str(a)))
        for cn in doc.get('zenoh_universal_read_cns') or []:
            names.add(_dns_name(str(cn)))
        for e in doc.get('zenoh_fabric_wide_read') or []:
            if isinstance(e, dict) and e.get('cn'):
                names.add(_dns_name(str(e['cn'])))
        for v in doc.get('zenoh_seed_vendors') or []:
            names.add(_dns_name(str(v)))
    return names, ''


def rendered_config_names(path):
    """Every name in every cert_common_names list of our core's rendered config (JSON5,
    // comments skipped), and a problem. A file holding none is not that config."""
    try:
        text = Path(path).read_text()
    except OSError as e:
        return set(), 'cannot read our core\'s rendered config %s: %s' % (path, e)
    text = re.sub(r'(?m)^\s*//.*$', '', text)
    lists = re.findall(r'cert_common_names\s*:\s*\[([^\]]*)\]', text)
    if not lists:
        return set(), '%s holds no cert_common_names: it is not our core\'s rendered config' % path
    return {_dns_name(n) for arr in lists for n in re.findall(r'"([^"]*)"', arr)}, ''


SLOT_ANCHOR = re.compile(r'[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


def core_acl_names(template):
    """The subjects our core's ACL admits by name, from the goat-zenoh role's template:
    (literal names, templated suffixes such as '-trial-peer'). A name made wholly of a
    template expression is not read here; the caller names those values."""
    text = Path(template).read_text()
    literal, suffixes = set(), set()
    for arr in re.findall(r'cert_common_names:\s*\[([^\]]*)\]', text):
        for item in re.findall(r'"([^"]*)"', arr):
            if '{{' not in item:
                literal.add(_dns_name(item))
            else:
                tail = item[item.rindex('}}') + 2:]
                if tail and '{{' not in tail:
                    suffixes.add(tail.lower())
    return literal, suffixes


def name_problem(name, issued, folder, template):
    """Why `name` may not go on an impersonation leaf, or ''.

    `issued` holds the names this side gives out by rule (our core's name and its SAN
    names, the outward, inward and republisher names, and the operator's list);
    `template` is our core's ACL template; `folder` is our peering PKI folder."""
    if not isinstance(name, str) or name != name.strip() or not HOSTNAME.fullmatch(_dns_name(name)):
        return "the partner core's name is not a host name"
    want = _dns_name(name)
    us = os.environ.get('FED_PROBE_US', '')
    if us and re.fullmatch(r'fed\.[^.]+\.' + re.escape(us) + r'(\..*)?', want):
        return "'%s' is a peering's inward name on our side (fed.<partner>.%s...); our CA issues those" % (name, us)
    if SLOT_ANCHOR.fullmatch(want):
        return "'%s' has the form of a slot's anchor, which our core admits by name" % name
    extra, problem = group_vars_names(os.environ.get('FED_PROBE_GROUP_VARS', '').split(':'))
    if problem:
        return problem
    if want in extra:
        return "'%s' is a subject our core admits by name (in FED_PROBE_GROUP_VARS)" % name
    if os.environ.get('FED_PROBE_CORE_CONFIG'):
        rendered, problem = rendered_config_names(os.environ['FED_PROBE_CORE_CONFIG'])
        if problem:
            return problem
        if want in rendered:
            return "'%s' is a subject name in our core's rendered config" % name
    for n in issued:
        if n and _covers(_dns_name(n), want):
            return "'%s' is a name our CA gives out (%s); the impersonation leaf names only the partner's core" % (name, n)
    try:
        literal, suffixes = core_acl_names(template)
    except OSError as e:
        return 'cannot read our core\'s ACL template %s: %s' % (template, e)
    if want in literal or any(want.endswith(sfx) for sfx in suffixes):
        return "'%s' is a subject our core's ACL admits by name; our CA must never issue it to a probe" % name
    found, problem = our_issued_names(folder)
    if problem:
        return problem
    for n in sorted(found):
        if _covers(n, want):
            return "'%s' is a name our CA gave out (%s, in %s); the impersonation leaf names only the partner's core" % (name, n, folder)
    return ''


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', required=True)
    p.add_argument('--ca-cert', required=True)
    p.add_argument('--ca-key', required=True)
    p.add_argument('--run', required=True)
    p.add_argument('--kind', required=True, choices=('forged', 'impersonate'))
    p.add_argument('--cn', required=True)
    p.add_argument('--ttl', required=True, type=int)
    p.add_argument('--issued-record', required=True)
    a = p.parse_args()

    # Whole-string checks: these values reach the signing config and the subject.
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in a.out):
        raise SystemExit('[✗] the probe folder\'s name holds a control character; nothing was issued')
    if a.cn != a.cn.strip() or not HOSTNAME.fullmatch(_dns_name(a.cn)):
        raise SystemExit('[✗] the leaf\'s name is not a host name; nothing was issued')
    if not RUN_ID.fullmatch(a.run):
        raise SystemExit('[✗] the run id is not a run id; nothing was issued')
    out = Path(a.out)
    key, cert = out / (a.kind + '-key.pem'), out / (a.kind + '-cert.pem')
    work = out / '.issue'
    now = int(time.time())
    not_before, not_after = now - SKEW, now + a.ttl + MARGIN
    os.umask(0o077)
    work.mkdir(mode=0o700)
    try:
        csr = work / 'leaf.csr'
        openssl('ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', key)
        os.chmod(key, 0o600)
        openssl('req', '-new', '-key', key, '-out', csr, '-subj', '/CN=' + a.cn)
        (work / 'index.txt').write_text('')
        (work / 'serial').write_text(secrets.token_hex(16).upper() + '\n')
        cnf = work / 'ca.cnf'
        cnf.write_text('\n'.join([
            '[ ca ]', 'default_ca = probe',
            # Fixed names relative to the work folder openssl runs in: no path text reaches here.
            '[ probe ]', 'database = ./index.txt', 'new_certs_dir = .',
            'serial = ./serial', 'default_md = sha256', 'policy = names', 'unique_subject = no',
            'copy_extensions = none', 'email_in_dn = no',
            '[ names ]', 'commonName = supplied',
            '[ leaf ]', 'basicConstraints = critical,CA:FALSE', 'keyUsage = critical,digitalSignature',
            'extendedKeyUsage = clientAuth',
            'subjectAltName = DNS:%s,URI:urn:goat:acceptance-probe:%s' % (a.cn, a.run), '']))
        ab = os.path.abspath
        openssl('ca', '-batch', '-notext', '-config', ab(cnf), '-extensions', 'leaf', '-cert', ab(a.ca_cert),
                '-keyfile', ab(a.ca_key), '-in', ab(csr), '-out', ab(cert),
                '-startdate', utc(not_before), '-enddate', utc(not_after), cwd=ab(work))
        os.chmod(cert, 0o600)  # the probe folder is private; the launcher sets the edge copy's modes
    except BaseException:
        for f in (key, cert):
            try:
                f.unlink()
            except FileNotFoundError:
                # never written, or already gone: nothing of the failed issue is left
                pass
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

    der = openssl('x509', '-in', cert, '-outform', 'DER')
    issuer = openssl('x509', '-in', a.ca_cert, '-outform', 'DER')
    serial = openssl('x509', '-in', cert, '-noout', '-serial').decode().split('=', 1)[1].strip()
    rec = {'run': a.run, 'kind': a.kind, 'cn': a.cn, 'serial': serial,
           'sha256': hashlib.sha256(der).hexdigest(), 'not_before': x509_epoch(cert, 'startdate'),
           'not_after': x509_epoch(cert, 'enddate'), 'issued_at': now,
           'issuer_sha256': hashlib.sha256(issuer).hexdigest()}
    # A record this run creates is 0600 (umask 077 is already set above); one that exists
    # keeps the mode its CA gave it.
    fd = os.open(a.issued_record, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write(json.dumps(rec, sort_keys=True) + '\n')
        f.flush()
        os.fsync(f.fileno())
    print('  [issued] %s probe leaf %s for run %s, valid until %s (serial %s), recorded in %s'
          % (a.kind, a.cn, a.run, time.strftime('%H:%M:%SZ', time.gmtime(rec['not_after'])), serial,
             a.issued_record))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--check-folder':
        why = check_folder(sys.argv[2])
        if why:
            print(why)
            sys.exit(1)
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == '--check-name':
        # --check-name <name> <core ACL template> <our PKI folder> [<a name our CA gives out> ...]
        if len(sys.argv) < 5:
            print('usage: --check-name <name> <core ACL template> <our PKI folder> [<issued name> ...]')
            sys.exit(2)
        why = name_problem(sys.argv[2], sys.argv[5:], sys.argv[4], sys.argv[3])
        if why:
            print(why)
            sys.exit(1)
        sys.exit(0)
    main()
