"""ci.yml's Rust jobs' inputs, derived by ops/ci/rust-inputs.py, name every file they read.

The derivation is ops/ci/goatbuilder-pr-inputs.py's, applied to the `rust`,
`rust-build` and `rust-test` jobs. These tests check its output against scans
of the Rust sources made here, independently of it: every `include_str!`,
`include_bytes!` and `include!` target and every tracked file a string literal
names under ops/, docs/ or .github/ must be an input. A fixture tree checks the
rules: both workspaces, `--workspace`, `cd DIR && cargo`, nextest archives,
walks of the repository root, and the calls whose strings name no file read.
"""

import importlib.util
import posixpath
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/rust-inputs.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CP = load("changed_paths", ROOT / "ops/ci/changed-paths.py")
INCLUDE = re.compile(r'\binclude(?:_str|_bytes)?!\s*\(\s*"([^"]+)"')
NAMED = re.compile(r'"((?:\.\./)*(?:ops|docs|\.github)/[^"\s]+)"')


def write_tree(r: Path, files: dict) -> None:
    for rel, text in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text)


class RustInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True).stdout.split()
        cls.files = set(subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split())
        # Every crate the jobs build: each workspace member and each crate directory printed whole.
        crates = set()
        for ws in ("", "crates"):
            t = tomllib.loads((ROOT / ws / "Cargo.toml").read_text())
            crates |= {posixpath.normpath(posixpath.join(ws, m)) for m in t["workspace"]["members"]}
        crates |= {p[:-3] for p in cls.out if p.endswith("/**") and p[:-3] + "/Cargo.toml" in cls.files}
        cls.crates = sorted(crates, key=len, reverse=True)
        cls.sources = sorted(f for f in cls.files if f.endswith(".rs") and any(f.startswith(c + "/") for c in crates))

    def starts(self, p):
        return bool(CP.matches([p], self.out))

    def crate_of(self, f):
        return next(c for c in self.crates if f.startswith(c + "/"))

    def test_the_known_inputs_are_derived(self):
        for p in (
            ".github/workflows/ci.yml",                       # the jobs' own definition
            "Cargo.lock", "crates/Cargo.lock",                # both workspaces
            "goat-relay/src/main.rs", "goat-relay-protocol/Cargo.toml",
            "crates/goat-cli/Cargo.toml", "crates/goatbuilder/tests/flows.rs",
            "vendor/zenoh-link-tls/Cargo.toml",               # a [patch] copy crates/Cargo.lock builds
            "ops/provenance/Cargo.toml",                      # a workspace root above a path dependency
            "ops/tutorials/check.sh",                         # the tutorials' rehearsals step
            "ops/ci/check-i18n-embed-fl-floor.sh",            # the i18n floor step
            "ops/ci/install-cargo-nextest.sh",                # rust-build
            "ops/relay-auth-probe/src/main.rs",               # event_protos.rs walks the root for .rs
            "docs/tutorials/00-goatlite.md",
            "ops/errors/catalog.yaml",
            "ops/bootstrap/build-image-karbon.sh",            # a family's `builder:`, checked to exist
            ".config/nextest.toml", "crates/.config/nextest.toml",   # absent today
            "rustfmt.toml", "crates/rustfmt.toml", "crates/.cargo/config.toml",
            "rust-toolchain.toml", "crates/rust-toolchain",
        ):
            self.assertTrue(self.starts(p), p)
        for p in (
            "signal-server/go.mod",                           # Go
            "terraform/modules/boundary-host/main.tf",        # no Rust source names it
            ".github/workflows/codeql.yml",                   # update.rs reads two named workflows only
            "README.md",                                      # a name joined onto a temporary checkout
            "tests/test_rpi_flash.py",
        ):
            self.assertFalse(self.starts(p), p)
        self.assertNotIn("ops/**", self.out)
        self.assertNotIn("docs/**", self.out)
        self.assertNotIn("**", self.out)

    def test_every_included_file_is_an_input(self):
        missed, outside = [], 0
        for f in self.sources:
            for m in INCLUDE.finditer((ROOT / f).read_text()):
                p = posixpath.normpath(posixpath.join(posixpath.dirname(f), m.group(1)))
                if p not in self.files:
                    continue
                outside += not p.startswith(self.crate_of(f) + "/")
                if not self.starts(p):
                    missed.append(f"{f}: {p}")
        self.assertGreater(outside, 20)
        self.assertEqual(missed, [])

    def test_every_file_a_literal_names_is_an_input(self):
        missed, named = [], set()
        for f in self.sources:
            text = "\n".join(line for line in (ROOT / f).read_text().splitlines() if not line.lstrip().startswith("//"))
            for m in NAMED.finditer(text):
                s = m.group(1)
                p = posixpath.normpath(posixpath.join(self.crate_of(f), s)) if s.startswith("..") else s
                if p in self.files:
                    named.add(p)
                    if not self.starts(p):
                        missed.append(f"{f}: {p}")
        self.assertGreater(len(named), 100)
        self.assertEqual(sorted(set(missed)), [])

    def test_every_path_a_test_requires_to_exist_is_an_input(self):
        """phases.rs and legibility.rs require each `read:` of the phase
        catalog to exist, targets.rs each family's `builder:` and
        `directions:`, and legibility.rs each docs/ path the tool prints,
        `///` lines (clap's --help) included."""
        import yaml
        need = set()
        for ph in yaml.safe_load((ROOT / "ops/phases/catalog.yaml").read_text())["phases"]:
            need.add(str(ph.get("read", "")).split("#")[0].split()[0] if ph.get("read") else "")
        for fam in sorted((ROOT / "ops/goatbuilder/families").glob("*.yaml")):
            models = (yaml.safe_load(fam.read_text()) or {}).get("models") or {}
            for m in (models.values() if isinstance(models, dict) else []):
                for k in ("builder", "directions"):
                    v = (m or {}).get(k) or ""
                    if v and not v.startswith("none: "):
                        need.add(v)
        doc = re.compile(r"(?:^|[^A-Za-z0-9_-])(docs/[A-Za-z0-9_./-]*[A-Za-z0-9_-]\.md)")
        for f in self.sources:
            if "/src/" in f:
                for line in (ROOT / f).read_text().splitlines():
                    if line.lstrip().startswith("///"):
                        need |= set(doc.findall(line))
        need = {p for p in need if p in self.files}
        self.assertGreater(len(need), 20)
        self.assertEqual(sorted(p for p in need if not self.starts(p)), [])

    def test_follows_both_workspaces_and_the_calls_that_read(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/ci.yml":
                    "jobs:\n  rust:\n    steps:\n"
                    "      - run: cargo test --workspace --locked\n"
                    "      - working-directory: tools\n        run: cargo build --workspace --locked\n"
                    "  rust-build:\n    steps:\n"
                    "      - run: (cd tools && cargo nextest archive --workspace --archive-file a.tar.zst)\n"
                    "  go:\n    steps:\n      - run: bash ops/go-only.sh\n",
                "Cargo.toml": "[workspace]\nmembers = [\"relay\"]\n",
                "Cargo.lock": "",
                "clippy.toml": "",
                "relay/Cargo.toml": "[package]\nname = \"relay\"\n",
                "relay/src/lib.rs": "",
                "tools/Cargo.toml": "[workspace]\nmembers = [\"cli\"]\n",
                "tools/Cargo.lock": "",
                "tools/cli/Cargo.toml": "[package]\nname = \"cli\"\n",
                "tools/cli/src/main.rs":
                    "const RE: &str = r\"\\(\"; fn f() { Regex::new(r\"(\\(\"); read(\"ops/after.yaml\"); }\n"
                    "fn g(p: &str) -> bool { p.starts_with(\"ops/prefix/\") }\n"
                    "fn h() { fs::remove_file(\"ops/gone.yaml\"); eprintln!(\"see docs/guide.md for the steps\"); read(\"docs/read.md\"); }\n",
                "tools/cli/tests/walk.rs":
                    "fn repo_root() -> PathBuf { Path::new(env!(\"CARGO_MANIFEST_DIR\")).join(\"../..\") }\n"
                    "fn walk(d: &Path, out: &mut Vec<PathBuf>) { for e in fs::read_dir(d) { if p.extension().is_some_and(|x| x == \"proto\") {} } }\n"
                    "fn t() { let root = repo_root(); walk(&root, &mut v); }\n"
                    "fn u() { let checkout = tmp.path(); fs::remove_file(checkout.join(\"TOP.md\")); checkout.join(\"NOTE.md\"); }\n"
                    "fn w() { for (svc, role) in [(\"proto\", \"a\")] {} root.join(x); }\n",
                "tools/cli/tests/crate_walk.rs":
                    "fn t() { let root = Path::new(env!(\"CARGO_MANIFEST_DIR\")); read_dir(root.join(\"docs\")); }\n",
                "ops/after.yaml": "", "ops/prefix/x.yaml": "", "ops/go-only.sh": "", "ops/gone.yaml": "",
                "docs/guide.md": "", "docs/read.md": "",
                "proto/a.proto": "", "docs/x.md": "", "TOP.md": "", "NOTE.md": "",
            })
            ri = load("rust_inputs_fixture", SCRIPT)
            out = sorted(ri.derive(r))

            def starts(p):
                return bool(CP.matches([p], out))
            for p in ("relay/src/lib.rs", "Cargo.lock", "tools/cli/src/main.rs", "tools/Cargo.lock",
                      "ops/after.yaml",       # after a pattern holding `\(`: brackets in strings are not counted
                      "proto/a.proto",        # walk(&root) with root = repo_root(): every .proto
                      "docs/read.md",         # a document the code opens
                      "docs/guide.md",        # a document a message prints
                      ".github/workflows/ci.yml"):
                self.assertTrue(starts(p), p)
            for p in ("ops/go-only.sh",       # another job's step
                      "clippy.toml",          # no step runs clippy
                      "ops/prefix/x.yaml",    # a prefix compared, not read
                      "ops/gone.yaml",        # a file removed, not read
                      "TOP.md", "NOTE.md",    # removed from, or joined onto, a temporary directory
                      "docs/x.md"):           # the crate's own docs/, under the crate
                self.assertFalse(starts(p), p)
            self.assertNotIn("proto/**", out)  # a tuple in a loop is not a list of directories walked

    def test_follows_checked_data_printed_docs_and_absent_configuration(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            write_tree(r, {
                ".github/workflows/ci.yml":
                    "jobs:\n  rust:\n    steps:\n"
                    "      - working-directory: tools\n        run: |\n"
                    "          cargo fmt --check\n          cargo clippy --workspace\n"
                    "          cargo nextest archive --workspace --archive-file a.tar.zst\n",
                "tools/Cargo.toml": "[workspace]\nmembers = [\"cli\"]\n",
                "tools/Cargo.lock": "",
                "clippy.toml": "", "tools/clippy.toml": "",
                "tools/cli/Cargo.toml": "[package]\nname = \"cli\"\n",
                "tools/cli/src/main.rs":
                    "/// Rotate the keys (docs/design/rotate.md).\n"
                    "// docs/design/plain-comment.md\n"
                    "struct Rotate;\n"
                    "fn families() -> PathBuf { repo().join(\"ops/families\") }\n"
                    "fn check() { for m in models { for path in [&m.builder, &m.directions] {\n"
                    "    assert!(repo().join(path).exists()); } } }\n",
                "ops/families/a.yaml": "models:\n  x:\n    builder: ops/build/x.sh\n"
                    "    directions: docs/ops/x.md\n    notes: see ops/build/unchecked.sh\n",
                "ops/build/x.sh": "", "ops/build/unchecked.sh": "",
                "docs/ops/x.md": "", "docs/design/rotate.md": "", "docs/design/plain-comment.md": "",
            })
            out = sorted(load("rust_inputs_fixture2", SCRIPT).derive(r))

            def starts(p):
                return bool(CP.matches([p], out))
            for p in ("ops/build/x.sh", "docs/ops/x.md",  # the keys the existence check reads
                      "docs/design/rotate.md",              # a /// line clap prints
                      "tools/.cargo/config.toml", ".cargo/config.toml", "tools/rust-toolchain.toml",
                      "rust-toolchain",                     # absent: cargo and rustup look upward
                      "tools/rustfmt.toml", ".rustfmt.toml",  # absent: cargo fmt runs
                      "tools/.config/nextest.toml",         # absent: nextest runs in tools
                      "tools/clippy.toml", "tools/.clippy.toml"):  # up to the first clippy.toml found
                self.assertTrue(starts(p), p)
            for p in ("ops/build/unchecked.sh",             # a key the check does not read
                      "docs/design/plain-comment.md",       # a // comment, never printed
                      ".config/nextest.toml",               # not a workspace nextest runs in
                      "clippy.toml"):                       # above the clippy.toml clippy finds
                self.assertFalse(starts(p), p)

    def test_not_run_leaves_a_path_out_only_where_its_file_names_it(self):
        ri = load("rust_inputs_table", SCRIPT)
        for (path, by), why in ri.NOT_RUN.items():
            self.assertIn(by, self.files, by)
            self.assertIn(path.split("*")[0].rstrip("/"), (ROOT / by).read_text(), (path, by))
            self.assertTrue(why.strip(), (path, by))


if __name__ == "__main__":
    unittest.main()
