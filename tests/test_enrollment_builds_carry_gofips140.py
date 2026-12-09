"""Every build of an enrollment binary in the tree carries GOFIPS140.

The eight binaries under ops/enrollment/cmd run on the Go Cryptographic Module
v1.0.0 (docs/design/validated-encryption-every-hop.md row 8): each is built with
GOFIPS140=v1.0.0-c2097c7c. A build or `go run` of one of them is a site, and so
is a build of `./cmd/$name` or a loop over `cmd/*/` that enters ops/enrollment
(on the same line, or in a file that sets `working-directory: ops/enrollment`).
A site carries GOFIPS140 when a line within 25 lines of it sets GOFIPS140 to
v1.0.0-c2097c7c (the step's env, the task's environment, or the command line
itself); in a YAML file the lines stop at the step or task that holds the site
(`- name:`). When the site's own line sets GOFIPS140, that line decides; a
setting on another site's line belongs to that site. A comment line is neither
a site nor a setting.

Sites that run the source in place (`go run`) or build only for a test or a
bench are the known list KNOWN_UNSET below, by file and line text. That list
only shrinks: a new site without GOFIPS140 fails this test, and so does an entry
the tree no longer holds. When the list is empty the test refuses any site
without GOFIPS140. NEGATIVE_CONTROL is the one build that leaves GOFIPS140 out
on purpose and for good: the probe's negative control, which must fail.

Run: python3 tests/test_enrollment_builds_carry_gofips140.py
"""
import collections
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BINARIES = (
    "bundle-create", "bundle-extract", "ca-init", "cert-sign", "intent-sign",
    "name-snapshot-sign", "wg-cp0-bundle-apply", "wg-cp0",
)
# ./cmd/<binary> or ops/enrollment/cmd/<binary>, not a path inside another tree
# ($FAKE/ops/enrollment/...) and not a package pattern (./cmd/wg-cp0/...).
TARGET = re.compile(
    r"(?:\./|(?<![\w/$}{.-])(?:\./)?ops/enrollment/)cmd/(?:%s)(?![\w-])(?!/)"
    % "|".join(re.escape(b) for b in BINARIES)
)
# ./cmd/$name or ./cmd/${name}: a site only on a line that also names ops/enrollment.
TARGET_GLOB = re.compile(r"\bin\s+cmd/\*/")
ENTERS_IN_FILE = re.compile(r"^\s*working-directory:\s*[\"']?ops/enrollment[\"']?\s*$", re.M)
STEP = re.compile(r"^\s*-\s+name:")
TARGET_VAR = re.compile(r"(?<![\w/])\./cmd/\$\{?[A-Za-z_]\w*\}?(?![\w/-])")
ASSIGNS = re.compile(r"\bGOFIPS140\s*[=:]")
SETTING = re.compile(r"\bGOFIPS140\s*[=:]\s*[\"']?v1\.0\.0-c2097c7c\b")
COMMENT = re.compile(r"^\s*(?:#|//)")
VERB_GO = re.compile(r"\bgo\s+(?:build|run|install)\b")
VERB_NEXT_TO_TARGET = re.compile(r"\b(?:run|build|install)\s+(?:\./)?(?:ops/enrollment/)?cmd/")
NOT_A_BUILD = re.compile(r"\bgo\s+(?:test|vet)\b")
WINDOW_BEFORE = 8
FIPS_WINDOW = 25
SKIP_SUFFIXES = (".md", ".golden.json")
SKIP_PREFIXES = ("ops/enrollment/tests/", "tests/test_enrollment_builds_carry_gofips140.py")

# (path, line number when listed, stripped line text). Matched on path and text, as a multiset;
# the line number is for the reader. Emptied by the change that puts these callers on GOFIPS140.
KNOWN_UNSET = [
    ("crates/goat-cli/src/cmd/admin.rs", 10107, "\"./cmd/bundle-create\".into(),"),
    ("crates/goat-cli/src/cmd/admin.rs", 10182, ".map_err(|e| anyhow::anyhow!(\"spawn `go run ./cmd/bundle-create`: {e}\"))?;"),
    ("crates/goatbuilder/src/pins.rs", 56, "pub const SIGNER_HINT: &str = \"re-sign with ops/enrollment/cmd/intent-sign (cd ops/enrollment && go run ./cmd/intent-sign --intent <path> --root-key <ca.key.age> --age-identity <keys.txt>) and commit intent.json and intent.json.sig together\";"),
    ("crates/goatbuilder/src/pins.rs", 2766, ".map_err(|e| goat_errors::coded(\"GB-320\", format!(\"could not start go run ./cmd/intent-sign: {e}\")))?;"),
    ("crates/goatbuilder/src/pins.rs", 2780, ".args([\"run\", \"./cmd/intent-sign\", \"--intent\", intent.to_str().unwrap_or(\"\"), \"--root-key\", key, \"--age-identity\", &format!(\"{home}/.config/age/keys.txt\"), \"--audit-log\", &audit]);"),
    ("crates/goatbuilder/src/standup.rs", 823, "\"if grep -qE 'name_snapshot_enabled:[[:space:]]*true' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null; then      python3 '{r}/ops/dns/generate-mesh-hosts.py';      if [ -f {ca_key} ]; then        ( cd '{r}/ops/enrollment' && go run ./cmd/name-snapshot-sign --snapshot '{r}/ops/dns/{site}/name-snapshot.json' --root-key {ca_key} --age-identity ~/.config/age/keys.txt --audit-log {audit} );      else echo {no_key}; fi;    else echo 'name_snapshot_enabled not true for {g} — skipping (ADR 1082)'; fi\")));"),
    ("crates/goatbuilder/tests/legibility.rs", 2449, ".any(|l| l.starts_with(\"go run ./cmd/intent-sign\")),"),
    ("ops/ansible/roles/wg-cp0-client/tests/role-fixture.sh", 86, "go build -o \"$WORKDIR/bundle-create\" ./cmd/bundle-create"),
    ("ops/ansible/roles/wg-cp0-client/tests/role-fixture.sh", 87, "go build -o \"$WORKDIR/ca-init\" ./cmd/ca-init"),
    ("ops/ansible/roles/wg-cp0-client/tests/role-fixture.sh", 102, "-o \"$WORKDIR/wg-cp0-bundle-apply\" ./cmd/wg-cp0-bundle-apply"),
    ("ops/consistency/python/goat_consistency/signing.py", 41, "\"(cd ops/enrollment && go run ./cmd/intent-sign \""),
    ("ops/e2e/live-canary.sh", 118, "(cd \"$WT/ops/enrollment\" && go run ./cmd/intent-sign --intent \"$I\" --root-key \"$K\" --age-identity \"$HOME/.config/age/keys.txt\" --audit-log \"$(dirname \"$S\")/ca-audit.jsonl\" >/dev/null)"),
    ("ops/e2e/overlay.py", 254, "sh([\"go\", \"run\", \"./cmd/ca-init\", \"--mode\", \"dev\", \"--out\", key, \"--recipients\", pub, \"--allow-single-recipient\", \"--id\", \"e2e-ca\","),
    ("ops/e2e/overlay.py", 290, "sh([\"go\", \"run\", \"./cmd/intent-sign\", \"--intent\", intent, \"--root-key\", key, \"--age-identity\", ident],"),
    ("ops/enrollment/cmd/wg-cp0-bundle-apply/integration_test.go", 73, "{\"./cmd/bundle-create\", bundleCreatePath},"),
    ("ops/enrollment/cmd/wg-cp0-bundle-apply/integration_test.go", 314, "cmd := exec.Command(\"go\", \"build\", \"-o\", bundleCreatePath, \"./cmd/bundle-create\")"),
    ("ops/enrollment/cmd/wg-cp0-bundle-apply/integration_test.go", 415, "cmd := exec.Command(\"go\", \"build\", \"-o\", bundleCreatePath, \"./cmd/bundle-create\")"),
    ("ops/enrollment/cmd/wg-cp0/bench-env/run-smoke.sh", 47, "go build -o \"${WORK}/wg-cp0\" ./cmd/wg-cp0"),
    ("ops/errors/catalog.yaml", 1148, "- \"cd ops/enrollment && go run ./cmd/intent-sign …   (the fix line names the goatnet)\""),
    ("ops/grant-crypto/conformance/portal-mint/run.sh", 28, "(cd \"$ROOT/ops/enrollment\" && go build -o \"$BIN\" ./cmd/cert-sign ./cmd/ca-init && go build -o \"$BIN\" filippo.io/age/cmd/age-keygen)"),
    ("ops/phases/catalog.yaml", 2585, "cd ops/enrollment && go run ./cmd/intent-sign --intent <intent.json> --root-key <key>"),
    ("ops/scripts/external-service-finish.py", 529, "run([\"go\", \"run\", \"./cmd/name-snapshot-sign\", \"--snapshot\", \"../dns/%s/name-snapshot.json\" % facts[\"zone_dir\"],"),
    ("ops/scripts/fastlane.sh", 401, "( cd \"$REPO/ops/enrollment\" && go run ./cmd/intent-sign \\"),
    ("ops/scripts/goat-standup.sh", 1251, "( cd '$REPO/ops/enrollment' && go run ./cmd/name-snapshot-sign --snapshot '$REPO/ops/dns/${SITE}/name-snapshot.json' --root-key ${CA_KEY_WORD} --age-identity ~/.config/age/keys.txt --audit-log ${AUDIT_WORD} ); \\"),
    ("ops/scripts/rc.sh", 516, "run bash -c \"cd '$WT/ops/enrollment' && go run ./cmd/intent-sign --intent '$I' --root-key '$K' --age-identity '$HOME/.config/age/keys.txt' --audit-log '$AUDIT_LOG' >/dev/null\""),
    ("tests/test_portal_installs_bundle_create.py", 76, "r = subprocess.run([\"go\", \"build\", \"-tags\", \"nopiv\", \"-o\", str(Path(d) / \"bundle-create\"), \"./cmd/bundle-create\"],"),
]

NEGATIVE_CONTROL = [
    (".github/workflows/enrollment.yml", 168, "( cd \"$RUNNER_TEMP/before/ops/enrollment\" && for c in cmd/*/; do go build -o \"$RUNNER_TEMP/before/bin/$(basename \"$c\")\" \"./$c\"; done )"),
]


def _norm(line):
    return re.sub(r"\.into\(\)|[\"'`,\[\]\\]|^\s*-\s", " ", line)


def sites(root=ROOT):
    """Yield (path, line number, stripped text, carries GOFIPS140) for each site."""
    files = subprocess.run(["git", "-C", str(root), "grep", "-lIE", r"cmd/(%s|\$|\*/)" % "|".join(BINARIES)],
                           capture_output=True, text=True).stdout.split("\n")
    for rel in files:
        if not rel or rel.endswith(SKIP_SUFFIXES) or rel.startswith(SKIP_PREFIXES):
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        lines = text.splitlines()
        enters = bool(ENTERS_IN_FILE.search(text))
        named = [bool(TARGET.search(x) or ((TARGET_VAR.search(x) or TARGET_GLOB.search(x))
                                            and ("ops/enrollment" in x or (TARGET_GLOB.search(x) and enters))))
                 and not COMMENT.match(x) for x in lines]
        yaml = rel.endswith((".yml", ".yaml"))
        for i, line in enumerate(lines):
            if not named[i] or NOT_A_BUILD.search(line):
                continue
            window = " ".join(_norm(x) for x in lines[max(0, i - WINDOW_BEFORE):i + 1])
            adjacent = " ".join(_norm(x) for x in lines[max(0, i - 1):i + 1])
            if not (VERB_GO.search(window) or VERB_NEXT_TO_TARGET.search(adjacent)):
                continue
            if ASSIGNS.search(line):
                carries = bool(SETTING.search(line))
            else:
                lo, hi = max(0, i - FIPS_WINDOW), min(len(lines), i + FIPS_WINDOW + 1)
                if yaml:
                    lo = next((j for j in range(i, lo - 1, -1) if STEP.match(lines[j])), lo)
                    hi = next((j for j in range(i + 1, hi) if STEP.match(lines[j])), hi)
                carries = any(SETTING.search(lines[j]) and not COMMENT.match(lines[j]) and not named[j]
                              for j in range(lo, hi))
            yield rel, i + 1, line.strip(), carries


def known_counts():
    return collections.Counter((rel, text) for rel, _, text in KNOWN_UNSET + NEGATIVE_CONTROL)


class EnrollmentBuildsCarryGofips140(unittest.TestCase):
    def setUp(self):
        self.found = list(sites())

    def test_every_site_carries_gofips140_or_is_known(self):
        budget = known_counts()
        new = []
        for rel, n, text, carries in self.found:
            if carries:
                continue
            if budget[(rel, text)] > 0:
                budget[(rel, text)] -= 1
            else:
                new.append("%s:%d: %s" % (rel, n, text))
        self.assertEqual(new, [], "build or go run of an enrollment binary without GOFIPS140=v1.0.0-c2097c7c "
                         "(design doc validated-encryption-every-hop, row 8):\n  " + "\n  ".join(new))

    def test_known_list_names_only_sites_the_tree_holds(self):
        unset = collections.Counter((rel, text) for rel, _, text, carries in self.found if not carries)
        stale = sorted("%s: %s" % key for key in (known_counts() - unset))
        self.assertEqual(stale, [], "KNOWN_UNSET entries with no site left: remove them:\n  " + "\n  ".join(stale))

    def test_the_scan_finds_the_build_sites_that_carry_it(self):
        carried = {(rel, text) for rel, _, text, carries in self.found if carries}
        for rel, fragment in (
            ("ops/scripts/controller-builds.sh", "go build -o bin/cert-sign ./cmd/cert-sign"),
            ("ops/scripts/controller-builds.sh", "go build -o bin/ca-init ./cmd/ca-init"),
            ("ops/scripts/controller-builds.sh", "go build -o bin/name-snapshot-sign ./cmd/name-snapshot-sign"),
            (".github/workflows/enrollment.yml", "for c in cmd/*/; do go build -trimpath"),
            (".github/workflows/wg-cp0-release.yml", "./cmd/wg-cp0"),
            (".github/workflows/wg-cp0-accessor.yml", "go build -trimpath -o /tmp/wg-cp0 ./cmd/wg-cp0"),
            ("ops/ansible/roles/goat-zenoh-portal/tasks/cert-sign-install.yml", "./cmd/cert-sign"),
            ("ops/ansible/roles/goat-zenoh-portal/tasks/bundle-create-install.yml", "./cmd/bundle-create"),
            ("ops/ansible/roles/wg-cp0-client/tasks/main.yml", "./cmd/wg-cp0-bundle-apply"),
            ("ops/ansible/operator-tier-onboard.yml", "./cmd/cert-sign"),
            ("ops/scripts/mint-site-certs.sh", "./cmd/$name"),
            ("ops/ansible/roles/snitch-bundle/tasks/bundle-extract.yml", "./cmd/bundle-extract"),
        ):
            self.assertTrue(any(r == rel and fragment in t for r, t in carried), "%s: no site found carrying GOFIPS140" % rel)


class ScanRefusesAnUnsetSite(unittest.TestCase):
    """The scan sees a new site without GOFIPS140 and passes the same site with it."""

    def _tree(self, body, name="new.sh"):
        import tempfile
        import shutil
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        (d / "ops/scripts").mkdir(parents=True)
        (d / "ops/scripts" / name).write_text(body)
        subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
        return d

    def test_unset_site_is_found(self):
        d = self._tree('cd ops/enrollment && go build -o bin/ca-init ./cmd/ca-init\n')
        self.assertEqual([(r, c) for r, _, _, c in sites(d)], [("ops/scripts/new.sh", False)])

    def test_set_site_carries(self):
        d = self._tree('cd ops/enrollment && GOFIPS140=v1.0.0-c2097c7c go build -o bin/ca-init ./cmd/ca-init\n')
        self.assertEqual([(r, c) for r, _, _, c in sites(d)], [("ops/scripts/new.sh", True)])

    def test_a_comment_naming_the_setting_does_not_carry(self):
        for comment in ("# built with GOFIPS140=v1.0.0-c2097c7c (row 8)", "// GOFIPS140: v1.0.0-c2097c7c", "# GOFIPS140"):
            d = self._tree(comment + '\ncd ops/enrollment && go build -o bin/ca-init ./cmd/ca-init\n')
            self.assertEqual([(r, c) for r, _, _, c in sites(d)], [("ops/scripts/new.sh", False)], comment)

    def test_a_commented_build_is_not_a_site(self):
        d = self._tree('#   cd ops/enrollment && go build ./cmd/ca-init\n//\tgo run ./ops/enrollment/cmd/intent-sign \\\n')
        self.assertEqual(list(sites(d)), [])

    def test_a_neighbouring_site_setting_does_not_carry(self):
        d = self._tree('go build -o bin/ca-init ./cmd/ca-init\n'
                       'env GOFIPS140=v1.0.0-c2097c7c go build -o bin/cert-sign ./cmd/cert-sign\n'
                       'env GOFIPS140=off go build -o bin/bundle-create ./cmd/bundle-create\n')
        self.assertEqual([(n, c) for _, n, _, c in sites(d)], [(1, False), (2, True), (3, False)])

    def test_a_cmd_glob_loop_is_a_site_and_the_step_bounds_the_setting(self):
        d = self._tree('jobs:\n  b:\n    defaults:\n      run:\n        working-directory: ops/enrollment\n    steps:\n'
                       '      - name: build\n        env:\n          GOFIPS140: v1.0.0-c2097c7c\n        run: |\n'
                       '          for c in cmd/*/; do go build -o "bin/$c" "./$c"; done\n'
                       '      - name: before\n        run: |\n'
                       '          for c in cmd/*/; do go build -o "before/$c" "./$c"; done\n', name="ci.yml")
        self.assertEqual([(n, c) for _, n, _, c in sites(d)], [(11, True), (14, False)])

    def test_the_setting_must_name_the_module_version(self):
        d = self._tree('cd ops/enrollment && GOFIPS140=latest go build -o bin/ca-init ./cmd/ca-init\n')
        self.assertEqual([(r, c) for r, _, _, c in sites(d)], [("ops/scripts/new.sh", False)])

    def test_a_variable_binary_built_in_ops_enrollment_is_a_site(self):
        d = self._tree('( cd "$R/ops/enrollment" && go build -o "bin/$name" "./cmd/$name" )\ngo build ./cmd/$name\n')
        self.assertEqual([(r, n, c) for r, n, _, c in sites(d)], [("ops/scripts/new.sh", 1, False)])

    def test_go_run_argv_is_found(self):
        d = self._tree('run(["go", "run", "./cmd/intent-sign", "--intent", p])\n')
        self.assertEqual([(r, c) for r, _, _, c in sites(d)], [("ops/scripts/new.sh", False)])

    def test_a_path_in_another_tree_and_a_package_pattern_are_not_sites(self):
        d = self._tree('mkdir -p "$FAKE/ops/enrollment/cmd/cert-sign"\ngo build ./cmd/wg-cp0/...\n')
        self.assertEqual(list(sites(d)), [])


if __name__ == "__main__":
    unittest.main()
