#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-saltlick-pin.py: the tested saltlick release is written in one place.

    ops/ci/check-saltlick-pin.py              check this tree
    ops/ci/check-saltlick-pin.py --self-test

saltlick, the peering directory, is released separately from goatcore.
ops/release/saltlick.pin names the one saltlick release goatcore is tested against:
its tag, the commit the tag names, and the digest of its image index. The federation
end-to-end harness, the real-client test and ops/release/works-with.md all read it.

A second copy drifts: the harness would test one release while the stated minimum
names another. So this refuses:

  - a pin file that does not hold exactly SALTLICK_TAG (vX.Y.Z), SALTLICK_COMMIT
    (40 hex) and SALTLICK_IMAGE (ghcr.io/usareur-af/saltlick@sha256:<64 hex>);
  - a saltlick image reference with a tag or a digest in any other tracked file;
  - the pinned commit or the pinned digest in any other tracked file;
  - a works-with.md whose saltlick row does not state the pinned tag and name the
    pin file.

A sentence that says which saltlick release added a route ("saltlick v0.6.0 and
later") is a statement about saltlick, not a pin, and is left alone.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIN = "ops/release/saltlick.pin"
WORKS_WITH = "ops/release/works-with.md"
SHAPES = {
    "SALTLICK_TAG": re.compile(r"v\d+\.\d+\.\d+"),
    "SALTLICK_COMMIT": re.compile(r"[0-9a-f]{40}"),
    "SALTLICK_IMAGE": re.compile(r"ghcr\.io/usareur-af/saltlick@sha256:[0-9a-f]{64}"),
}
IMAGE_REF = re.compile(r"usareur-af/saltlick(:\w[\w.-]*|@sha256:[0-9a-f]{64})", re.IGNORECASE)
# This file's self-test writes references of both kinds.
SELF = "ops/ci/check-saltlick-pin.py"


def read_pin(text):
    """(values, problems) of a pin file's text."""
    values, problems = {}, []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in SHAPES:
            problems.append(f"{PIN}:{n}: not one of {', '.join(SHAPES)}=<value>")
        elif key in values:
            problems.append(f"{PIN}:{n}: {key} is set twice")
        elif not SHAPES[key].fullmatch(value):
            problems.append(f"{PIN}:{n}: {key} is not of the form {SHAPES[key].pattern}")
        else:
            values[key] = value
    problems += [f"{PIN}: {k} is missing" for k in SHAPES if k not in values and
                 not any(f" {k} " in p for p in problems)]
    return values, problems


def problems_in(files, pin_text):
    """files: {tracked path: text}. Every reason the tree does not hold one pin."""
    values, problems = read_pin(pin_text)
    if problems:
        return problems
    digest = values["SALTLICK_IMAGE"].rsplit(":", 1)[1]
    for path, text in sorted(files.items()):
        if path in (PIN, SELF):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if IMAGE_REF.search(line):
                problems.append(f"{path}:{n}: a saltlick image with a tag or digest; the release is "
                                f"written only in {PIN}: read it from there, or name the file")
            elif values["SALTLICK_COMMIT"] in line or digest in line:
                problems.append(f"{path}:{n}: a copy of the pinned saltlick commit or digest; it is "
                                f"written only in {PIN}")
    rows = [l for l in files.get(WORKS_WITH, "").splitlines() if l.startswith("|") and "saltlick" in l.lower()]
    if len(rows) != 1:
        problems.append(f"{WORKS_WITH}: expected one table row for saltlick, found {len(rows)}")
    else:
        if f"`{values['SALTLICK_TAG']}` or later" not in rows[0]:
            problems.append(f"{WORKS_WITH}: the saltlick row does not state `{values['SALTLICK_TAG']}` or "
                            f"later, the release {PIN} names")
        if PIN not in rows[0]:
            problems.append(f"{WORKS_WITH}: the saltlick row does not name {PIN}")
    return problems


def tracked():
    names = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True)
    out = {}
    for name in names.stdout.decode().split("\0"):
        p = ROOT / name
        if not name or not p.is_file() or p.is_symlink():
            continue
        try:
            out[name] = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # a binary file holds no reference a reader would copy
    return out


def self_test():
    pin = ("# comment\nSALTLICK_TAG=v1.2.3\nSALTLICK_COMMIT=" + "a" * 40 +
           "\nSALTLICK_IMAGE=ghcr.io/usareur-af/saltlick@sha256:" + "b" * 64 + "\n")
    row = f"| [saltlick](https://example.org) | `v1.2.3` or later | see {PIN} |\n"
    good = {PIN: pin, WORKS_WITH: row, "docs/x.md": "saltlick v0.6.0 and later list every route\n"}
    cases = [
        ("one pin, a stated minimum, a feature sentence", good, pin, 0),
        ("an image tag in a document", {**good, "docs/y.md": "image `ghcr.io/usareur-af/saltlick:v1.2.3`\n"}, pin, 1),
        ("an image tag latest in a compose file", {**good, "ops/c.yml": "image: ghcr.io/usareur-af/saltlick:latest\n"}, pin, 1),
        ("an image tag main in a script", {**good, "ops/z.sh": "docker pull ghcr.io/usareur-af/saltlick:main\n"}, pin, 1),
        ("an image digest in a script", {**good, "ops/z.sh": 'I="ghcr.io/USAREUR-AF/saltlick@sha256:' + "c" * 64 + '"\n'}, pin, 1),
        ("the pinned commit copied", {**good, "ops/z.sh": "REF=" + "a" * 40 + "\n"}, pin, 1),
        ("the pinned digest copied", {**good, "ops/z.sh": "D=" + "b" * 64 + "\n"}, pin, 1),
        ("works-with states another release", {**good, WORKS_WITH: row.replace("v1.2.3", "v1.0.0")}, pin, 1),
        ("works-with does not name the pin file", {**good, WORKS_WITH: row.replace(PIN, "the pin")}, pin, 1),
        ("no saltlick row", {**good, WORKS_WITH: "| other | x | y |\n"}, pin, 1),
        ("a tag that is not a release", good, pin.replace("v1.2.3", "main"), 1),
        ("a short commit", good, pin.replace("a" * 40, "a" * 7), 1),
        ("an image by tag", good, pin.replace("@sha256:" + "b" * 64, ":v1.2.3"), 1),
        ("a line that is not a key", good, pin + "export X=1\n", 1),
        ("a key set twice", good, pin + "SALTLICK_TAG=v1.2.4\n", 1),
        ("a key missing", good, pin.replace("SALTLICK_TAG=v1.2.3\n", ""), 1),
    ]
    bad = 0
    for what, files, text, want in cases:
        got = problems_in(files, text)
        if bool(got) != bool(want):
            print(f"[self-test FAIL] {what}: {got}")
            bad += 1
    print(f"check-saltlick-pin self-test: {'FAIL' if bad else 'ok'} ({len(cases)} cases)")
    return 1 if bad else 0


def main(argv):
    if argv[1:] == ["--self-test"]:
        return self_test()
    if argv[1:]:
        print(__doc__)
        return 2
    files = tracked()
    if PIN not in files:
        print(f"check-saltlick-pin: {PIN} is missing")
        return 1
    found = problems_in(files, files[PIN])
    for p in found:
        print(p)
    print(f"check-saltlick-pin: {'%d problem(s)' % len(found) if found else 'ok'}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
