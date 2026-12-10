#!/usr/bin/env python3
"""ops/e2e/vm/types/example-overlay-tag.sh: an overlay type whose source is pinned
by a signed tag (gate J26).

The type file writes a synthetic repository whose tag is signed with an SSH key
made for the run, and an overlay type that pins its plays by that tag and key.
Its cases then sign the tag's name with another key, move it with the signer's
key to a later commit, and serve the first tag again. Here each of those is run
against the repository alone, and the tag is checked the way goatbuilder checks
it: an annotated tag whose one SSH signature `ssh-keygen -Y verify` accepts for
the declared key alone, in git's namespace."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/example-overlay-tag.sh"


def bash(work, body):
    """The type file sourced with run.sh's WORK and CLONE, then `body`; JOIN does nothing."""
    script = f'set -euo pipefail; WORK="{work}"; CLONE="{work}/goat"; JOIN=(true); . "{TYPE}"\n{body}'
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=120,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(work), "GIT_CONFIG_NOSYSTEM": "1"})
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def signed_by(repo, tag, signer, work):
    """Whether `tag` in `repo` is an annotated tag that `signer` alone signed."""
    if git(repo, "cat-file", "-t", f"refs/tags/{tag}") != "tag":
        return False
    obj = subprocess.run(["git", "-C", str(repo), "cat-file", "tag", f"refs/tags/{tag}"], capture_output=True, check=True).stdout
    at = obj.find(b"-----BEGIN SSH SIGNATURE-----")
    if at < 0:
        return False
    allowed, sig = Path(work) / "allowed", Path(work) / "sig"
    allowed.write_text(f'goat-source namespaces="git" {signer}\n')
    sig.write_bytes(obj[at:])
    v = subprocess.run(["ssh-keygen", "-Y", "verify", "-n", "git", "-I", "goat-source", "-f", str(allowed), "-s", str(sig)],
                       input=obj[:at], capture_output=True)
    return v.returncode == 0


def tagger_time(repo, tag):
    head = git(repo, "cat-file", "tag", f"refs/tags/{tag}")
    return int(re.search(r"^tagger .*> (\d+) ", head, re.M).group(1))


class ExampleOverlayTag(unittest.TestCase):
    src = TYPE.read_text() if TYPE.exists() else ""

    def tree(self, d, more=""):
        return bash(d, 'type_tree "$CLONE"\nprintf "%s\\n" "$TAG_SOURCE" "$TAG_SIGNER" "$TAG_NAME" "$TAG_COMMIT"\n' + more)

    def test_the_type_pins_its_source_by_a_tag_its_declared_key_signed(self):
        with tempfile.TemporaryDirectory() as d:
            source, signer, tag, commit = self.tree(d).splitlines()[:4]
            t = yaml.safe_load((Path(d) / "goat/ops/goatbuilder/overlay/targets/example-overlay-tag.yaml").read_text())
            self.assertEqual(t["type"], "example-overlay-tag")
            self.assertEqual(t["source"], {"repository": f"file://{source}", "tag": tag, "signer": signer})
            self.assertRegex(signer, r"\Assh-ed25519 [A-Za-z0-9+/]+={0,3}\Z")
            self.assertEqual(t["phases"][0]["plays"][0]["from"], "source")
            self.assertTrue(signed_by(source, tag, signer, d))
            self.assertEqual(git(source, "rev-parse", f"refs/tags/{tag}^{{commit}}"), commit)
            self.assertIn("release one", git(source, "show", f"{commit}:roles/example-overlay-tag-marker/tasks/main.yml"))

    def test_another_keys_tag_then_the_signers_move_then_the_first_tag_served_again(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.tree(d, 'other_key_tag\nprintf "%s\\n" "$TAG_COMMIT2"\n'
                               'git -C "$TAG_SOURCE" rev-parse "refs/tags/$TAG_NAME" > "$WORK/after-other"\n'
                               'signer_moves_tag\ngit -C "$TAG_SOURCE" rev-parse "refs/tags/$TAG_NAME" > "$WORK/after-move"\n'
                               'git -C "$TAG_SOURCE" cat-file tag "refs/tags/$TAG_NAME" > "$WORK/moved-object"\n'
                               'first_tag_again\nprintf "%s\\n" "$TAG_FIRST"\n')
            source, signer, tag, commit, commit2, first = out.splitlines()[:6]
            d = Path(d)
            # After the cases: the first tag object is served again under the name.
            self.assertEqual(git(source, "rev-parse", f"refs/tags/{tag}"), first)
            self.assertTrue(signed_by(source, tag, signer, d))
            self.assertNotEqual(commit, commit2)
            self.assertIn("release two", git(source, "show", f"{commit2}:roles/example-overlay-tag-marker/tasks/main.yml"))
            # The signer's moved tag names release two, made after the first.
            moved = (d / "moved-object").read_text()
            self.assertIn(f"object {commit2}\n", moved)
            first_time = tagger_time(source, tag)
            moved_time = int(re.search(r"^tagger .*> (\d+) ", moved, re.M).group(1))
            self.assertGreater(moved_time, first_time)
            # Another key's tag, under the name, is not the signer's.
            other = (d / "after-other").read_text().strip()
            self.assertNotIn(other, (first, (d / "after-move").read_text().strip()))
            other_obj = git(source, "cat-file", "tag", other)
            self.assertIn(f"object {commit2}\n", other_obj + "\n")

    def test_the_cases_run_in_order_and_read_each_outcome_on_the_machine(self):
        c = self.src[self.src.index("type_cases() {"):]
        names = ["phase-13", "tag-play-ran", "other-key-refused", "other-key-changed-nothing", "signer-moved-tag",
                 "moved-tag-play-ran", "changed-copy-refused", "first-tag-again-refused"]
        order = [c.index(f"step {n} ") for n in names]
        self.assertEqual(order, sorted(order))
        line = lambda n: next(l for l in c.splitlines() if f"step {n} " in l)
        self.assertIn('"is not signed by"', line("other-key-refused"))
        self.assertIn('"an older signed tag served again"', line("first-tag-again-refused"))
        for n in ("other-key-refused", "changed-copy-refused", "first-tag-again-refused"):
            self.assertRegex(line(n), r"step \S+ 1 \"GB-420\"")
        self.assertIn('"!release two"', line("other-key-changed-nothing"))

    def test_the_type_runs_in_ci_and_is_described(self):
        wf = yaml.safe_load((ROOT / ".github/workflows/vm-types.yml").read_text())
        self.assertIn("example-overlay-tag", wf["jobs"]["amd64"]["strategy"]["matrix"]["type"])
        self.assertIn("| example-overlay-tag |", (ROOT / "ops/e2e/vm/README.md").read_text())


if __name__ == "__main__":
    unittest.main()
