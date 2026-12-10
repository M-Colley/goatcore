#!/usr/bin/env python3
"""Check the peering edge's certificate material before the role installs it.

Runs on the controller, where phase 8 (mint-peering-leaves.sh) left the leaves
and phase 5 (directory.py, or the hand exchange) left the partner's CA. It reads
and writes nothing on the edge: the role installs the files only when this exits 0.

TRUST ASSUMPTION. The agreement file on the controller is taken as the verified
agreement: phase 6 verified its signatures, and this script does not verify them
again. Whoever can write the controller's working directory can change what is
checked here.

Each file is read once (no symlink, regular files only) into a private temporary
directory; every check runs on those copies, and the checksums printed are of
those same bytes, so the role installs exactly what was checked.

Checks, all of them, reporting every failure rather than the first:
  - the agreement names exactly two distinct parties, one of them the partner;
  - each leaf file holds exactly one certificate; each key has mode 0600 and
    belongs to its certificate (public keys compared as DER). With --keys-on-edge
    (a two-driver peering: the edge made its own two keys in phase 2, and phase 8
    signed their requests), no key is read here: a key file in --src-dir is
    refused, never installed, and the `public_keys:` line gives each leaf's public
    key (PEM), which the role compares on the edge with the key the edge holds;
  - each leaf carries the identity the agreement derives, as mint-peering-leaves.sh
    does: outward CN fed.<us>.<them>.01, inward CN fed.<them>.<us>.01, an exact
    subject, a DNS SAN equal to that CN, and basicConstraints CA:FALSE; neither
    leaf is our CA or the partner CA itself;
  - our CA file (--our-ca) holds a certificate for each CA the agreement names
    for us: our ca_fingerprint, and on an agreement v2 our ca_fingerprint_next
    (ADR 1242 decision 4: our-ca.pem follows our own set). With --our-ca-mode
    exact (the role installs the file) or without it (a file placed by hand) it
    holds those and nothing else, each once: a root or other issuer beside them is
    refused, and the refusal names the file. No CA of our set signs a CA of the
    partner's set. It never holds a CA of the partner's set, and the agreement never
    names one CA in both parties' sets;
  - each leaf chains to one CA of OUR set as the agreement names it, for TLS
    client and server use, with default trust locations disabled, and is valid
    for at least --min-valid-seconds;
  - the partner CA file holds exactly one certificate per CA the agreement names
    for the partner, in any order: its ca_fingerprint, and on an agreement v2 its
    ca_fingerprint_next (ADR 1242; v1's grammar has no next CA, so a v1
    agreement's member that says so is not read). Each is a CA (CA:TRUE) valid
    for at least --min-valid-seconds, whose SHA-256 over DER is one the agreement
    names. Every certificate in that file is trusted on the partner-facing
    listener, so one the agreement does not name is refused, not ignored.
  - with --only-distrusted (mount mode), only this: the partner CA file the edge
    mounts holds none of the --distrusted CAs;
  - a partner CA this peering distrusted (--distrusted, from goatbuilder's
    `rotate <partner> ca distrust`, kept in the peering's CA rotation record) is
    left out of that set: the file holds the agreement's set less the distrusted
    CAs and never one of them, so the listener accepts no leaf a distrusted CA
    issued. With every CA of theirs distrusted the file is empty: the listener
    then trusts no partner CA.

Usage:
  check-peering-certs.py --src-dir <pki> --partner-ca <pem> --agreement <json>
                         --partner-id <id> --our-ca <pem|-> [--our-ca-mode hand|exact]
                         [--partner-fingerprint sha256:<hex>]
                         [--min-valid-seconds N] [--keys-on-edge]

Exit 0, one `ok:` line per check and a `checksums:` line (JSON, SHA-1 of each
source file as checked), and with --keys-on-edge a `public_keys:` line (JSON,
each leaf's public key as PEM), or exit 1 and one `refused:` line per failure.
"""
import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

LEAVES = ("peering-outward", "peering-inward")
FINGERPRINT = re.compile(r"^sha256:[0-9a-f]{64}$")
SOVEREIGN_ID = re.compile(r"^[A-Za-z0-9_-]+$")
PEM_CERT = re.compile(rb"-----BEGIN CERTIFICATE-----\s.*?-----END CERTIFICATE-----", re.S)
MAX_BYTES = 1 << 20
PEM_BEGIN, PEM_END = b"-----BEGIN CERTIFICATE-----", b"-----END CERTIFICATE-----"
STANDARD_FORM = "a CA file holds only CERTIFICATE blocks in the standard form"
BASE64_LINE = re.compile(rb"^[A-Za-z0-9+/=]+$")


class Refused(Exception):
    pass


def openssl(*args, data=None):
    result = subprocess.run(["openssl", *map(str, args)], input=data, capture_output=True,
                            env={**os.environ, "LC_ALL": "C"})
    return result.returncode, result.stdout, result.stderr.decode(errors="replace").strip()


def last_line(text, default="openssl failed"):
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else default


def read_once(path):
    """The file's bytes and mode, read through one descriptor: no symlink, regular file only."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as e:
        raise Refused(f"cannot open {path}: {e.strerror}" + (" (a symlink is refused)" if os.path.islink(path) else ""))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused(f"{path} is not a regular file")
        data = b""
        while len(data) <= MAX_BYTES:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            data += chunk
        if len(data) > MAX_BYTES:
            raise Refused(f"{path} is larger than {MAX_BYTES} bytes")
        return data, stat.S_IMODE(st.st_mode)
    finally:
        os.close(fd)


def ca_file_ders(pem):
    """The DER of each certificate in a CA file. The file holds only CERTIFICATE
    blocks in the standard form, with blank lines between them (CRLF line ends
    are accepted); anything else in it is refused."""
    ders, body = [], None
    for n, line in enumerate(pem.split(b"\n"), 1):
        line = line[:-1] if line.endswith(b"\r") else line
        if body is None:
            if not line.strip():
                continue
            if line != PEM_BEGIN:
                raise Refused(f"line {n} is not part of a CERTIFICATE block; {STANDARD_FORM}")
            body = []
        elif line == PEM_END:
            try:
                der = base64.b64decode(b"".join(body), validate=True)
            except (ValueError, binascii.Error):
                raise Refused(f"the certificate block ending at line {n} does not decode; {STANDARD_FORM}") from None
            if not der:
                raise Refused(f"the certificate block ending at line {n} is empty; {STANDARD_FORM}")
            ders.append(der)
            body = None
        elif BASE64_LINE.match(line):
            body.append(line)
        else:
            raise Refused(f"line {n} inside a certificate block is not base64, so the block does not decode; {STANDARD_FORM}")
    if body is not None:
        raise Refused(f"the last certificate block is not closed; {STANDARD_FORM}")
    return ders


def standard_pem(der):
    """One certificate in standard form: 64-column base64, LF line ends."""
    b = base64.b64encode(der)
    return PEM_BEGIN + b"\n" + b"\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + b"\n" + PEM_END + b"\n"


def der_of(pem):
    rc, out, err = openssl("x509", "-outform", "DER", data=pem)
    if rc:
        raise Refused("not a readable certificate: " + last_line(err))
    return out


def sha256(der):
    return "sha256:" + hashlib.sha256(der).hexdigest()


def text_of(path):
    rc, out, err = openssl("x509", "-in", path, "-noout", "-text")
    if rc:
        raise Refused(f"{path}: not a readable certificate: {last_line(err)}")
    return out.decode(errors="replace")


def extension(text, name):
    m = re.search(r"X509v3 " + re.escape(name) + r":[^\n]*\n\s*([^\n]+)", text)
    return m[1].strip() if m else None


def public_key_der(path, certificate):
    if certificate:
        rc, pem, err = openssl("x509", "-in", path, "-pubkey", "-noout")
        if rc:
            return None, err
        rc, der, err = openssl("pkey", "-pubin", "-outform", "DER", data=pem)
    else:
        rc, der, err = openssl("pkey", "-in", path, "-passin", "pass:", "-pubout", "-outform", "DER")
    return (None, err) if rc else (der, "")


def read_agreement(raw, path, partner):
    """(us, ours_set, theirs_set) from the agreement, each set being that party's
    ca_fingerprint and, on an agreement v2, its ca_fingerprint_next; or Refused
    naming what is wrong."""
    try:
        ag = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise Refused(f"{path} is not JSON: {e}")
    parties = ag.get("parties") if isinstance(ag, dict) else None
    if not isinstance(parties, list) or len(parties) != 2 or not all(isinstance(p, dict) for p in parties):
        raise Refused(f"{path} must carry `parties` as a list of exactly two objects")
    ids = [p.get("sovereign_id") for p in parties]
    if not all(isinstance(i, str) and SOVEREIGN_ID.match(i) for i in ids):
        raise Refused(f"{path}: every party needs a sovereign_id of letters, digits, '-' or '_' (it names {ids})")
    if ids[0] == ids[1]:
        raise Refused(f"{path} names the same sovereign_id twice ({ids[0]})")
    if partner not in ids:
        raise Refused(f"{path} does not name '{partner}' as a party (it names {ids})")
    them = parties[ids.index(partner)]
    ours = parties[1 - ids.index(partner)]
    v2 = ag.get("spec") == "federation-agreement/v2"

    def ca_set(party):
        fps = [party.get("ca_fingerprint", "")]
        if v2 and "ca_fingerprint_next" in party:
            fps.append(party.get("ca_fingerprint_next"))
        return fps

    return ours["sovereign_id"], ca_set(ours), ca_set(them)


def only_distrusted(a):
    """Mount mode (goat_zenoh_edge_install_certs off): the edge trusts the
    partner CA file it mounts as placed, so its CAs are checked here against the
    distrusted list alone. Any distrusted CA in it is refused; it is never
    trusted again."""
    refused = []
    distrusted = [d.strip().lower() for d in a.distrusted]
    for fp in distrusted:
        if not FINGERPRINT.match(fp):
            refused.append(f"the distrusted partner CA {fp!r} (goat_zenoh_edge_distrusted_cas) is not sha256:<64 lowercase hex>")
    name = a.our_ca_name or a.partner_ca
    try:
        pem = sys.stdin.buffer.read(MAX_BYTES + 1) if a.partner_ca == "-" else read_once(a.partner_ca)[0]
        if len(pem) > MAX_BYTES:
            raise Refused(f"is larger than {MAX_BYTES} bytes")
        held = [sha256(der) for der in ca_file_ders(pem)]
    except Refused as e:
        refused.append(f"partner CA {name} cannot be read: {e}")
        held = []
    for fp in held:
        if fp in distrusted:
            refused.append(f"partner CA {name} holds {fp}, a CA this peering distrusted; it is never trusted again. "
                           f"goatbuilder federate rotate {a.partner_id} ca distrust --fingerprint {fp} rewrites the "
                           "file without it.")
    if not refused:
        print(f"ok: partner CA {name} holds none of the distrusted CAs ({', '.join(distrusted) or 'none'}); "
              f"it holds {', '.join(held) or 'no CA'}")
    for line in refused:
        print("refused: " + line)
    return 1 if refused else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only-distrusted", action="store_true",
                    help="mount mode: check only that --partner-ca (the file the edge trusts, '-' for "
                         "stdin) holds no --distrusted CA")
    ap.add_argument("--src-dir")
    ap.add_argument("--partner-ca", required=True)
    ap.add_argument("--agreement")
    ap.add_argument("--partner-id", required=True)
    ap.add_argument("--our-ca", help="our CA as PEM, '-' for stdin")
    ap.add_argument("--our-ca-name", default="",
                    help="the path our CA was read from, named in a refusal when --our-ca is '-'")
    ap.add_argument("--our-ca-mode", choices=("hand", "exact"), default="hand",
                    help="exact: our CA file holds exactly our set (the role installs it); "
                         "hand: placed by hand; it holds exactly our set too")
    ap.add_argument("--partner-fingerprint", default="")
    ap.add_argument("--distrusted", action="append", default=[],
                    help="a partner CA fingerprint this peering distrusted; repeatable")
    ap.add_argument("--min-valid-seconds", type=int, default=0)
    ap.add_argument("--keys-on-edge", action="store_true",
                    help="the edge holds its own keys: read none here, and print each leaf's public key")
    a = ap.parse_args()
    if a.only_distrusted:
        return only_distrusted(a)
    missing = [f"--{n.replace('_', '-')}" for n in ("src_dir", "agreement", "our_ca") if getattr(a, n) is None]
    if missing:
        ap.error("the following arguments are required: " + ", ".join(missing))

    ok, refused = [], []
    sums = {}
    written = {}  # the edge's CA files, written from the certificates read
    public_keys = {}

    def emit():
        for line in ok:
            print("ok: " + line)
        for line in refused:
            print("refused: " + line)
        if not refused:
            print("checksums: " + json.dumps(sums, sort_keys=True))
            print("ca-files: " + json.dumps(written, sort_keys=True))
            if a.keys_on_edge:
                print("public_keys: " + json.dumps(public_keys, sort_keys=True))
        return 1 if refused else 0

    # Read our CA from stdin before anything can return early: a writer whose
    # reader has exited gets a broken pipe, and Ansible then loses this output.
    stdin_ca = sys.stdin.buffer.read(MAX_BYTES + 1) if a.our_ca == "-" else None

    if a.min_valid_seconds < 0:
        refused.append("--min-valid-seconds must not be negative")
        return emit()

    # --- the agreement -------------------------------------------------------------
    try:
        raw, _ = read_once(a.agreement)
        us, ours_set, theirs_set = read_agreement(raw, a.agreement, a.partner_id)
    except Refused as e:
        refused.append(f"cannot use the agreement: {e}. It is phase 6's output ({a.agreement}).")
        return emit()
    theirs_fp, ours_fp = theirs_set[0], ours_set[0]
    if a.partner_fingerprint:
        if a.partner_fingerprint != theirs_fp:
            refused.append(f"goat_zenoh_edge_partner_ca_fingerprint is {a.partner_fingerprint}, but the agreement "
                           f"names {theirs_fp} for '{a.partner_id}'. Remove the setting or correct it; the "
                           "agreement is the record both parties signed.")
    named = [("our ca_fingerprint", ours_fp), (f"'{a.partner_id}'s ca_fingerprint", theirs_fp)]
    named += [("our ca_fingerprint_next", fp) for fp in ours_set[1:]]
    named += [(f"'{a.partner_id}'s ca_fingerprint_next", fp) for fp in theirs_set[1:]]
    for what, fp in named:
        if not isinstance(fp, str) or not FINGERPRINT.match(fp):
            refused.append(f"the agreement's {what} is not sha256:<64 lowercase hex>: {fp!r}")
    distrusted = [d.strip().lower() for d in a.distrusted]
    for fp in distrusted:
        if not FINGERPRINT.match(fp):
            refused.append(f"the distrusted partner CA {fp!r} (goat_zenoh_edge_distrusted_cas) is not sha256:<64 lowercase hex>")
    if len(set(theirs_set)) != len(theirs_set):
        refused.append(f"the agreement names '{a.partner_id}'s next CA equal to its current CA ({theirs_fp}); "
                       "a next CA is a different CA")
    if len(set(ours_set)) != len(ours_set):
        refused.append(f"the agreement names our next CA equal to our current CA ({ours_fp}); "
                       "a next CA is a different CA")
    shared = sorted(set(ours_set) & set(theirs_set))
    if shared:
        refused.append(f"the agreement names {', '.join(shared)} in both parties' sets; a CA vouches for one "
                       "party's leaves only, so it is refused rather than trusted for both")
    if refused:
        return emit()
    # The partner's CAs the listener trusts: the agreement's set, less the distrusted.
    trusted = [fp for fp in theirs_set if fp not in distrusted]
    expected_cn = {"peering-outward": f"fed.{us}.{a.partner_id}.01",
                   "peering-inward": f"fed.{a.partner_id}.{us}.01"}

    with tempfile.TemporaryDirectory(prefix="edge-cert-check-") as tmp:
        os.chmod(tmp, 0o700)

        def stage(src, name):
            data, mode = read_once(src)
            dst = os.path.join(tmp, name)
            with open(dst, "wb") as f:
                f.write(data)
            sums[src] = hashlib.sha1(data).hexdigest()
            return dst, data, mode

        # --- the partner CA: one CA certificate per fingerprint the agreement names -
        partner_ders = []
        partner_files = []  # (fingerprint, the file holding that partner CA alone)
        names = ", ".join(trusted) or "none"
        less = f", less the distrusted {', '.join(fp for fp in theirs_set if fp in distrusted)}" if len(trusted) < len(theirs_set) else ""
        try:
            _, partner_pem, _ = stage(a.partner_ca, "partner-ca.pem")
            certs = [standard_pem(d) for d in ca_file_ders(partner_pem)]
            written["partner-ca.pem"] = b"".join(certs).decode()
            for cert in certs:
                got = sha256(der_of(cert))
                if got in distrusted:
                    raise Refused(f"holds {got}, a CA this peering distrusted; it is never trusted again. Phase 5's "
                                  "output (theirs-ca.pem) holds their other CAs alone: run the distrust again.")
            if len(certs) != len(trusted):
                raise Refused(f"holds {len(certs)} certificates; it must hold exactly {len(trusted)}, one per CA "
                              f"whose fingerprint the agreement names for '{a.partner_id}' ({names}{less}). Every "
                              "certificate in it would be trusted on the partner-facing listener.")
            for n, cert in enumerate(certs):
                der = der_of(cert)
                got = sha256(der)
                if got not in trusted:
                    raise Refused(f"has fingerprint {got}, but the agreement names {names} for "
                                  f"'{a.partner_id}'. Do not install it: ask the partner which CA is current, and "
                                  "fetch it again (phase 5).")
                if der in partner_ders:
                    raise Refused(f"holds {got} more than once; it must hold each CA the agreement names once.")
                partner_ders.append(der)
                one = os.path.join(tmp, f"partner-ca-{n}.pem")
                with open(one, "wb") as f:
                    f.write(cert + b"\n")
                partner_files.append((got, one))
                bc = extension(text_of(one), "Basic Constraints") or ""
                if not bc.startswith("CA:TRUE"):
                    raise Refused(f"is not a CA certificate (basicConstraints {bc or 'absent'}).")
                rc, _, _ = openssl("x509", "-in", one, "-noout", "-checkend", a.min_valid_seconds)
                if rc:
                    raise Refused(f"expires within {a.min_valid_seconds} seconds (or has expired). Ask the partner "
                                  "for their current CA; the agreement names its fingerprint.")
            ok.append(f"partner CA {a.partner_ca} holds one CA per fingerprint the agreement names ({names}{less})")
        except Refused as e:
            refused.append(f"partner CA {a.partner_ca} {e}" if str(e).startswith(("holds", "has", "is", "expires"))
                           else f"partner CA: {e}. It is phase 5's output (theirs-ca.pem).")

        # --- our CA: one certificate per CA the agreement names for us ------------
        our_ders = {}   # fingerprint -> DER, in our set's order
        anchors = {}    # fingerprint -> the file holding that CA alone
        try:
            if stdin_ca is not None and len(stdin_ca) > MAX_BYTES:
                raise Refused(f"our CA on stdin is larger than {MAX_BYTES} bytes")
            our_pem = stdin_ca if stdin_ca is not None else read_once(a.our_ca)[0]
            where = (f"goat_zenoh_edge_our_ca_path {a.our_ca_name}, read from the edge" if a.our_ca_name
                     else "goat_zenoh_edge_our_ca_path, read from the edge") if a.our_ca == "-" else a.our_ca
            try:
                certs = [standard_pem(d) for d in ca_file_ders(our_pem)]
            except Refused as e:
                refused.append(f"our CA ({where}): {e}")
                certs = []
            written["our-ca.pem"] = b"".join(certs).decode()
            if (a.our_ca_mode == "exact") and len(certs) != len(ours_set):
                refused.append(f"our CA ({where}) holds {len(certs)} certificates; it must hold exactly "
                               f"{len(ours_set)}, one per CA the agreement names for us ({', '.join(ours_set)}). "
                               "Every certificate in it is trusted for our core's side of the edge.")
            for c in certs:
                try:
                    fp = sha256(der_of(c))
                except Refused as e:
                    refused.append(f"our CA ({where}) holds a block that is {e}; supply our CA set only "
                                   f"({', '.join(ours_set)}), each once.")
                    continue
                if fp in theirs_set:
                    refused.append(f"our CA ({where}) holds the partner's CA {fp}; our CA file holds our own "
                                   "set alone, never a CA of the partner's.")
                elif fp in ours_set and fp not in our_ders:
                    our_ders[fp] = der_of(c)
                    anchors[fp] = os.path.join(tmp, f"our-ca-{len(anchors)}.pem")
                    with open(anchors[fp], "wb") as f:
                        f.write(c + b"\n")
                elif (a.our_ca_mode == "exact"):
                    refused.append(f"our CA ({where}) holds {fp}, which the agreement does not name for us "
                                   f"({', '.join(ours_set)}), or holds one of ours twice.")
                else:
                    # Placed by hand, the file holds exactly the agreement's CAs for us too
                    # (ADR 1242 decision 4): a root or other issuer beside them is refused.
                    rc, subj, _ = openssl("x509", "-noout", "-subject", "-nameopt", "RFC2253", data=c + b"\n")
                    name = subj.decode(errors="replace").strip().partition("=")[2].strip() if rc == 0 else "?"
                    what = f"{fp}, one of ours, a second time" if fp in ours_set else f"{fp} ({name}), which the agreement does not name for us"
                    refused.append(f"our CA ({where}) holds {what}. A file placed by hand names exactly the "
                                   f"agreement's CAs for us: supply our CA set only ({', '.join(ours_set)}), "
                                   "each once, and no root or other issuer beside them.")
            # No CA of our set may sign a CA of the partner's set.
            for ofp, ofile in anchors.items():
                for pfp, pfile in partner_files:
                    if openssl("verify", "-no-CAfile", "-no-CApath", "-partial_chain", "-trusted", ofile,
                               pfile)[0] == 0:
                        refused.append(f"our CA ({where}) {ofp} also signs the partner's CA {pfp}; a CA of our "
                                       "set may not sign a CA of the partner's set.")
            for fp in ours_set:
                if fp not in our_ders:
                    refused.append(f"our CA ({where}) holds no certificate with the fingerprint the agreement names "
                                   f"for us ({fp}); the leaves cannot be checked against the CA the partner "
                                   "was told about.")
        except Refused as e:
            refused.append(f"our CA: {e}")

        trust = ["-no-CAfile", "-no-CApath"]
        _, h_out, h_err = openssl("verify", "-help")
        if b"-no-CAstore" in h_out or "-no-CAstore" in h_err:
            trust.append("-no-CAstore")

        # --- the leaves -------------------------------------------------------------
        for name in LEAVES:
            src_cert = os.path.join(a.src_dir, name + ".pem")
            src_key = os.path.join(a.src_dir, name + "-key.pem")
            if a.keys_on_edge and os.path.lexists(src_key):
                refused.append(f"{name}: {src_key} is a key beside the certificate, and the edge made its own "
                               "key for this leaf (phase 2): a key is never installed from here. Remove it; "
                               "the edge driver's <work> holds only what the hand-off carries.")
                continue
            try:
                cert, cert_pem, _ = stage(src_cert, name + ".pem")
                if not a.keys_on_edge:
                    key, _, key_mode = stage(src_key, name + "-key.pem")
            except Refused as e:
                refused.append(f"{name}: {e}. Run phase 8 (mint-peering-leaves.sh).")
                continue
            failed = len(refused)
            blocks = PEM_CERT.findall(cert_pem)
            if len(blocks) != 1:
                refused.append(f"{name}: {src_cert} holds {len(blocks)} certificates; it must hold exactly the one "
                               "leaf phase 8 minted, because every certificate in it is presented to the peer.")
                continue
            if not a.keys_on_edge and key_mode != 0o600:
                refused.append(f"{name}: {src_key} has mode {key_mode:04o}; a private key must be 0600.")
            try:
                leaf_der = der_of(blocks[0])
                text = text_of(cert)
            except Refused as e:
                refused.append(f"{name}: {src_cert}: {e}")
                continue
            if leaf_der in our_ders.values() or leaf_der in partner_ders:
                refused.append(f"{name}: {src_cert} is a CA certificate itself, not a leaf minted under it.")
                continue
            cpub, cerr = public_key_der(cert, True)
            kpub, kerr = (cpub, b"") if a.keys_on_edge else public_key_der(key, False)
            if cpub is None or kpub is None:
                refused.append(f"{name}: unreadable {'certificate ' + src_cert if cpub is None else 'key ' + src_key}: "
                               f"{last_line(cerr or kerr)}")
                continue
            if a.keys_on_edge:
                rc, pem, err = openssl("pkey", "-pubin", "-inform", "DER", "-pubout", data=cpub)
                if rc:
                    refused.append(f"{name}: {src_cert}'s public key cannot be written as PEM: {last_line(err)}")
                    continue
                public_keys[name] = pem.decode().strip()
            if cpub != kpub:
                refused.append(f"{name}: {src_key} does not belong to {src_cert} (their public keys differ). "
                               "Re-run phase 8 for this leaf; do not pair files by hand.")

            # The identity the agreement derives, as mint-peering-leaves.sh mints it.
            want = expected_cn[name]
            rc, subj, _ = openssl("x509", "-in", cert, "-noout", "-subject", "-nameopt", "RFC2253")
            subject = subj.decode(errors="replace").strip().partition("=")[2].strip() if rc == 0 else ""
            if subject != "CN=" + want:
                refused.append(f"{name}: {src_cert} has subject '{subject}', but the agreement derives "
                               f"'CN={want}'. It was minted for another peering or by hand; re-run phase 8.")
            san = extension(text, "Subject Alternative Name") or ""
            dns = {s.strip()[4:].lower() for s in san.split(",") if s.strip().startswith("DNS:")}
            if want.lower() not in dns:
                refused.append(f"{name}: {src_cert} has no DNS SAN '{want}' (SANs: {san or 'none'}).")
            bc = extension(text, "Basic Constraints")
            if bc != "CA:FALSE":
                refused.append(f"{name}: {src_cert} must carry basicConstraints CA:FALSE (it has {bc or 'none'}).")

            chained = None
            if anchors:
                # Each CA of our set alone as the only anchor; the leaf must chain to one
                # for both purposes. -partial_chain: our named CA may be an intermediate
                # under a shared root; with default locations disabled it is still the
                # only anchor.
                why = ""
                for fp, anchor_path in anchors.items():
                    for purpose in ("sslserver", "sslclient"):
                        rc, out, err = openssl("verify", *trust, "-partial_chain", "-trusted", anchor_path,
                                               "-purpose", purpose, cert)
                        if rc:
                            why = why or f"{purpose}: {last_line(err or out.decode(errors='replace'), 'verify failed')}"
                            break
                    else:
                        chained = fp
                        break
                if chained is None:
                    refused.append(f"{name}: {src_cert} does not chain to our CA {' or '.join(anchors)}: {why}")
                rc, _, _ = openssl("x509", "-in", cert, "-noout", "-checkend", a.min_valid_seconds)
                if rc:
                    refused.append(f"{name}: {src_cert} expires within {a.min_valid_seconds} seconds (or has "
                                   "expired). Re-run phase 8 with --rotate.")
            if len(refused) == failed and chained:
                held = "its key is the edge's own, compared on the edge" if a.keys_on_edge else "key matches"
                ok.append(f"{name}: CN={want}, {held}, chains to our CA {chained}")

    return emit()


if __name__ == "__main__":
    sys.exit(main())
