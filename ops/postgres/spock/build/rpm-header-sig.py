#!/usr/bin/env python3
"""Check an installed package's header signature against one pinned OpenPGP key.

    rpm-header-sig.py <package> <key.asc> <primary-key-fingerprint>

rpm 4.16 (Rocky 9) does not verify a signature made by a signing subkey, and
pgEdge signs its RPMs with one, so this script checks the signature with gpg
instead. It takes the package's header from the rpmdb, rebuilds the signed
header region (the bytes rpm signs and digests: the header magic, the region's
index count and data length, its index entries and its data), checks that
region against the header's own SHA256HEADER digest, and verifies the header's
RSAHEADER signature over it with gpg, against a keyring that holds only the
given key file. It passes only when gpg reports a good signature (GOODSIG: the
key is neither expired nor revoked) and a valid one (VALIDSIG) whose primary
key fingerprint is the pinned one. Any other outcome exits 1.
"""
import hashlib
import os
import struct
import subprocess
import sys
import tempfile

import rpm

HEADER_MAGIC = b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
RPMTAG_HEADERIMMUTABLE = 63


def signed_region(blob):
    """The signed header region of a header blob as rpm stores it."""
    il, _dl = struct.unpack(">II", blob[:8])
    entries = blob[8:8 + il * 16]
    data = blob[8 + il * 16:]
    tag, _typ, off, _cnt = struct.unpack(">iiii", entries[:16])
    if tag != RPMTAG_HEADERIMMUTABLE:
        raise ValueError("the header does not start with its immutable region")
    _, _, trailer_off, _ = struct.unpack(">iiii", data[off:off + 16])
    ril = -trailer_off // 16
    rdl = off + 16
    if not 0 < ril <= il or rdl > len(data):
        raise ValueError("the immutable region's trailer is out of range")
    return HEADER_MAGIC + struct.pack(">II", ril, rdl) + entries[:ril * 16] + data[:rdl]


def fail(message):
    print("rpm-header-sig: " + message, file=sys.stderr)
    sys.exit(1)


def verify(package, region, digest, signature, key_file, want_fpr):
    """Return gpg's VALIDSIG fields for a good signature by the pinned primary key; exit 1 otherwise."""
    if hashlib.sha256(region).hexdigest() != digest:
        fail("%s: the rebuilt header region does not match its SHA256HEADER %s" % (package, digest))
    if not signature:
        fail("%s: the header carries no RSA header signature" % package)
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        region_file = os.path.join(home, "header")
        sig_file = os.path.join(home, "header.sig")
        with open(region_file, "wb") as f:
            f.write(region)
        with open(sig_file, "wb") as f:
            f.write(signature)
        gpg = ["gpg", "--homedir", home, "--batch", "--no-auto-key-retrieve"]
        subprocess.run(gpg + ["--quiet", "--import", key_file], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        status = subprocess.run(gpg + ["--status-fd", "1", "--verify", sig_file, region_file],
                                capture_output=True, text=True).stdout
    lines = [line.split() for line in status.splitlines()]
    # GOODSIG: good, by a key that is neither expired nor revoked (gpg then says
    # EXPKEYSIG or REVKEYSIG, and still writes VALIDSIG).
    good = any(len(f) >= 3 and f[1] == "GOODSIG" for f in lines)
    for fields in lines:
        # [GNUPG:] VALIDSIG <signing fpr> <date> <ts> <exp> <ver> <res> <pk-algo> <hash-algo> <class> <primary fpr>
        if good and len(fields) >= 12 and fields[1] == "VALIDSIG" and fields[11].upper() == want_fpr:
            return fields
    fail("%s: no good header signature by primary key %s:\n%s" % (package, want_fpr, status.strip()))


def main(argv):
    if len(argv) != 4:
        fail("usage: rpm-header-sig.py <package> <key.asc> <primary-key-fingerprint>")
    package, key_file, want_fpr = argv[1], argv[2], argv[3].upper()
    ts = rpm.TransactionSet()
    headers = [
        h for h in ts.dbMatch()
        if package in (h[rpm.RPMTAG_NAME], h.format("%{NAME}-%{VERSION}-%{RELEASE}"))
    ]
    if len(headers) != 1:
        fail("%s: %d installed headers, want 1" % (package, len(headers)))
    header = headers[0]
    region = signed_region(header.unload())
    digest = header.format("%{SHA256HEADER}")
    fields = verify(package, region, digest, header[rpm.RPMTAG_RSAHEADER], key_file, want_fpr)
    print("%s: header signed by %s (primary %s); region sha256 %s"
          % (package, fields[2], fields[11], digest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
