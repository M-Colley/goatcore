#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh under --preset full: the run's sites go into grow's goatbuilder.yaml.

A full-preset founder's goatbuilder.yaml is the one `goatbuilder grow` wrote (preset full,
the env-file secrets store, deploy.cloud none, the goatnet's groups). The harness's
joining-site and node legs used to overwrite it. gb_yaml now merges the run's sites into
it (ops/e2e/vm/goatbuilder-yaml-merge.py) and writes each site on one line, because later
legs add a class by editing that line with sed. Each piece runs here as the harness runs it."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
MERGE = ROOT / "ops/e2e/vm/goatbuilder-yaml-merge.py"

# What goatbuilder 0.12.0 `grow --yes` writes for the harness's goatlite (zagros at 10.88.0.2).
GROWN = """# written by goatbuilder grow from goatlite.yaml (docs/design/goatlite-growth.md §6).
schema: goatbuilder/v1
preset: full
secrets:
  store: env-file
repo:
  source: example-org/example-repo
  image_namespace: ghcr.io/example-org
components:
  netbird-mgmt:
    declared_in: ops/pins/fleet-pins.yaml
environments:
- name: zagros
  converger: push-ansible
  transport: direct
  groups:
  - zagros_hosts
  sites:
  - name: zagros
    role: founder
    classes:
      core: {}
promotion:
  path:
  - name: zagros
    kind: rung
    environment: zagros
deploy:
  ssh_user: ubuntu
  owner: admin@example.org
  cloud: none
  cross_goatnet: false
"""


class FullPresetSites(unittest.TestCase):
    src = SCRIPT.read_text()

    def heredoc(self, after):
        """The goatbuilder.yaml text the harness sends to gb_yaml at `after`, for zagros and beta."""
        i = self.src.index(after)
        body = self.src[self.src.index("<<EOF\n", i) + 6:self.src.index("\nEOF\n", i)]
        return body.replace("$NET", "zagros").replace("$JSITE", "beta").replace("$CLASS", "core")

    def merged(self, run_text, *groups):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "goatbuilder.yaml"
            f.write_text(GROWN)
            args = ["python3", str(MERGE), str(f)] + [x for g in groups for x in ("--group", g)]
            p = subprocess.run(args, input=run_text, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            return f.read_text()

    def test_joining_site_keeps_what_grow_wrote(self):
        out = self.merged(self.heredoc('gb_yaml "$JG" <<EOF'), "beta_hosts")
        doc = yaml.safe_load(out)
        self.assertEqual(doc["preset"], "full")
        self.assertEqual(doc["secrets"], {"store": "env-file"})
        self.assertEqual(doc["deploy"]["cloud"], "none")
        self.assertEqual(doc["deploy"]["owner"], "admin@example.org")
        env = doc["environments"][0]
        self.assertEqual(env["transport"], "direct")
        self.assertEqual(env["groups"], ["zagros_hosts", "beta_hosts"])
        self.assertEqual([s["name"] for s in env["sites"]], ["zagros", "beta"])
        self.assertEqual(env["sites"][1], {"name": "beta", "role": "joiner", "joins": "zagros", "classes": {"core": {}}})

    def test_later_legs_still_add_classes_by_sed(self):
        """The network-jump leg edits the founder's line; the obs leg edits the joining site's."""
        out = self.merged(self.heredoc('gb_yaml "$JG" <<EOF'), "beta_hosts")
        seds = [
            r"s/^\(      - {name: zagros, role: founder, classes: {core: {}\)}}$/\1, network-jump: {}}}/",
            r"s/^\(      - {name: beta, role: joiner, joins: zagros, classes: {core: {}\)}}$/\1, obs: {}}}/",
        ]
        for leg in ("network-jump: {}}}/' ops/goatbuilder/goatbuilder.yaml", "obs: {}}}/' ops/goatbuilder/goatbuilder.yaml"):
            self.assertIn(leg, self.src)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "g.yaml"
            f.write_text(out)
            for e in seds:
                subprocess.run(["sed", "-i", e, str(f)], check=True)
            sites = yaml.safe_load(f.read_text())["environments"][0]["sites"]
        self.assertEqual(sites[0]["classes"], {"core": {}, "network-jump": {}})
        self.assertEqual(sites[1]["classes"], {"core": {}, "obs": {}})

    def test_node_leg_keeps_grow_and_drops_its_sites(self):
        doc = yaml.safe_load(self.merged(self.heredoc("  gb_yaml <<EOF")))
        self.assertEqual(doc["preset"], "full")
        self.assertEqual(doc["environments"][0]["groups"], ["zagros_hosts"])
        self.assertNotIn("sites", doc["environments"][0])

    def test_lite_writes_whole_and_full_merges(self):
        fn = re.search(r"\ngb_yaml\(\) \{\n.*?\n\}\n", self.src, re.S).group(0)
        for preset, want in (("lite", "cat > ops/goatbuilder/goatbuilder.yaml"),
                             ("full", "goatbuilder-yaml-merge.py ops/goatbuilder/goatbuilder.yaml --group beta_hosts")):
            script = 'on_laptop() { printf "%s\\n" "$1"; }\n' + fn + f"PRESET={preset}\ngb_yaml beta_hosts </dev/null\n"
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertIn(want, p.stdout, p.stderr)

    def test_full_box_is_larger(self):
        line = re.search(r'\nif \[ "\$PRESET" = full \]; then BOX_MEM=.*\n', self.src).group(0)
        for preset, mem, disk in (("lite", "8192", ""), ("full", "12288", "80G")):
            script = f'BOX_MEM="${{FOUNDER_BOX_MB:-8192}}"; BOX_DISK=""\nPRESET={preset}{line}echo "$BOX_MEM ${{BOX_DISK:+$BOX_DISK}}"\n'
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.stdout.split(), [mem] + ([disk] if disk else []), p.stderr)

    def test_full_standup_has_the_owner_grow_wrote(self):
        """Under full, standup reads the bootstrap owner from $OWNER_EMAIL (no goatlite.yaml is
        left to read it from). Each step runs under `bash -lc`, so the full-preset block puts
        the deploy.owner grow wrote into the laptop's ~/.profile."""
        line = next(l for l in self.src.splitlines() if "OWNER_EMAIL" in l and "~/.profile" in l)
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "goatcore/ops/goatbuilder").mkdir(parents=True)
            (Path(home) / "goatcore/ops/goatbuilder/goatbuilder.yaml").write_text(GROWN)
            script = 'on_laptop() { bash -c "$1"; }\ndie() { echo "$*" >&2; exit 1; }\nRECORD=' + home + '\n' + line.strip() + "\n"
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env={"HOME": home, "PATH": "/usr/bin:/bin"})
            self.assertEqual(p.returncode, 0, p.stderr)
            prof = (Path(home) / ".profile").read_text()
            got = subprocess.run(["bash", "-c", ". ~/.profile; printf %s \"$OWNER_EMAIL\""], capture_output=True, text=True, env={"HOME": home, "PATH": "/usr/bin:/bin"}).stdout
        self.assertEqual(got, "admin@example.org", prof)
        self.assertLess(self.src.index("goatbuilder grow --yes"), self.src.index(line))

    def test_refuses_a_file_grow_did_not_write(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "goatbuilder.yaml"
            f.write_text("schema: goatbuilder/v1\nenvironments: []\n")
            p = subprocess.run(["python3", str(MERGE), str(f)], input="", capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 2)
            self.assertIn("goatbuilder grow", p.stderr)


if __name__ == "__main__":
    unittest.main()
