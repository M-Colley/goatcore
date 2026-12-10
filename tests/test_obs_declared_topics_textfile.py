#!/usr/bin/env python3
"""node-exporter in the obs stack starts on a fresh tree, and reads a supplied declared-topics file.

node-exporter v1.8.2 reads one textfile directory (--collector.textfile.directory
cannot be repeated). The stack mounts ./expected-vendors/textfile there read-only.
A second bind of one file to a path inside that read-only mount cannot start:
runc must create the mount point inside the read-only directory, and stops on
"read-only file system". goatcore carries no declared-topics file, so on a fresh
tree Docker also made the missing source a directory on the host.

1. No service of the stack binds a path inside another of its own read-only mounts.
2. obs.yml copies expected-topics/textfile/goat_declared_topic.prom, when the
   deployment supplies one, into the collector directory, and removes a copy whose
   source is gone and a directory the old bind left at the source path.
3. With docker on PATH and GOAT_OBS_COMPOSE_TEST=1, `docker compose up` of
   node-exporter alone on a copy of the tree with nothing generated starts it.

Run: python3 -m pytest tests/test_obs_declared_topics_textfile.py -v
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path, PurePosixPath

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
TREE = ROOT / "ops/compose/goat-obs"
COMPOSE = TREE / "docker-compose.yml"
OBS = ROOT / "ops/ansible/obs.yml"
TASKS = ROOT / "ops/ansible/tasks/obs-declared-topics.yml"
TOPICS = "expected-topics/textfile/goat_declared_topic.prom"
COLLECTOR = "expected-vendors/textfile"


def rendered(**hostvars):
    """docker-compose.yml as obs.yml's template task renders it."""
    e = jinja2.Environment(keep_trailing_newline=True)
    e.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1", "on")
    return e.from_string(COMPOSE.read_text()).render(**hostvars)


def services(**hostvars):
    return yaml.safe_load(rendered(**hostvars))["services"]


def binds(service):
    """(source, target, read-only) of each volume."""
    out = []
    for v in service.get("volumes", []) or []:
        if isinstance(v, dict):
            out.append((v.get("source", ""), PurePosixPath(v["target"]), bool(v.get("read_only"))))
        else:
            parts = v.split(":")
            ro = len(parts) > 2 and "ro" in parts[2].split(",")
            out.append((parts[0], PurePosixPath(parts[1]), ro) if len(parts) > 1 else ("", PurePosixPath(parts[0]), False))
    return out


class NoMountInsideAnother(unittest.TestCase):
    def test_no_service_binds_a_path_inside_another_read_only_mount(self):
        nested = []
        for name, s in {**services(), **services(minio_tls_enabled=True)}.items():
            bs = binds(s)
            for _, t, _ in bs:
                for src, p, ro in bs:
                    # The mount point is made inside the parent mount, which a read-only
                    # one refuses. A bind of the host's root (/:/host) already holds each
                    # one under it (/host/proc is the host's /proc).
                    if p != t and p in t.parents and ro and src != "/":
                        nested.append(f"{name}: {t} inside the read-only {p}")
        self.assertEqual(nested, [])

    def test_node_exporter_reads_the_one_collector_dir(self):
        ne = services()["node-exporter"]
        dirs = [c for c in ne["command"] if c.startswith("--collector.textfile.directory=")]
        self.assertEqual(dirs, ["--collector.textfile.directory=/textfile"])
        self.assertTrue(any(str(v).startswith(f"./{COLLECTOR}:/textfile") for v in ne["volumes"]))


class EveryImageIsPinned(unittest.TestCase):
    """Each image is pinned by digest (test_obs_compose_pins_are_multiarch.py checks
    each digest is a multi-platform index)."""

    def test_every_image_names_a_digest(self):
        # An image the deployer sets through .env, ${VAR:-default}, is pinned
        # when its default is; the deployer refuses a value without a digest
        # (tasks/postgres-exporter-db-tls-assert.yml).
        unpinned = [f"{n}: {s['image']}" for n, s in {**services(), **services(minio_tls_enabled=True)}.items()
                    if "image" in s and not re.search(r"@sha256:[0-9a-f]{64}$", s["image"])
                    and not re.fullmatch(r"\$\{[A-Z0-9_]+:-[^}]+@sha256:[0-9a-f]{64}\}", s["image"])]
        self.assertEqual(unpinned, [])


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class ObsPlacesTheTopicsFile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / COLLECTOR).mkdir(parents=True)
        (self.tmp / "expected-topics/textfile").mkdir(parents=True)

    def play(self):
        p = self.tmp / "p.yml"
        p.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.include_tasks": str(TASKS)}],
        }]))
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
        return subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", str(p),
             "-e", f"compose_dest_dir={self.tmp}", "-e", "obs_topics_owned=false",
             "-e", f"ansible_python_interpreter={shutil.which('python3')}"],
            capture_output=True, text=True, env=env)

    def test_obs_yml_includes_it_after_the_collector_dir_and_before_the_stack_starts(self):
        tasks = [t for play in yaml.safe_load(OBS.read_text()) for t in play.get("tasks", [])]
        text = [str(t) for t in tasks]
        at = [i for i, t in enumerate(text) if "obs-declared-topics.yml" in t]
        self.assertEqual(len(at), 1, "obs.yml includes tasks/obs-declared-topics.yml once")
        made = min(i for i, t in enumerate(text) if "node-exporter-textfile-dir.yml" in t and "expected-vendors/textfile" in t)
        up = min(i for i, t in enumerate(tasks) if t.get("name") == "docker compose up -d")
        self.assertLess(made, at[0])
        self.assertLess(at[0], up)

    def test_a_supplied_topics_file_lands_in_the_collector_dir(self):
        (self.tmp / TOPICS).write_text('goat_declared_topic{vendor="a",key_pattern="a/b/*"} 1\n')
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1500:])
        self.assertEqual((self.tmp / COLLECTOR / "goat_declared_topic.prom").read_text(),
                         'goat_declared_topic{vendor="a",key_pattern="a/b/*"} 1\n')

    def test_no_topics_file_leaves_none_and_removes_a_stale_copy(self):
        (self.tmp / COLLECTOR / "goat_declared_topic.prom").write_text("stale 1\n")
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1500:])
        self.assertFalse((self.tmp / COLLECTOR / "goat_declared_topic.prom").exists())

    def test_the_directory_the_old_bind_left_is_removed(self):
        (self.tmp / TOPICS).mkdir()
        r = self.play()
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1500:])
        self.assertFalse((self.tmp / TOPICS).exists())
        self.assertFalse((self.tmp / COLLECTOR / "goat_declared_topic.prom").exists())


@unittest.skipUnless(shutil.which("docker") and os.environ.get("GOAT_OBS_COMPOSE_TEST") == "1",
                     "needs docker: set GOAT_OBS_COMPOSE_TEST=1")
class NodeExporterStartsOnAFreshTree(unittest.TestCase):
    def test_compose_up_of_node_exporter_alone_starts_it(self):
        # A failing run leaves the root-owned directory Docker made for a missing bind source.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            tree = Path(d) / "obs"
            shutil.copytree(TREE, tree)
            (tree / "docker-compose.yml").write_text(rendered())
            (tree / COLLECTOR).mkdir(parents=True, exist_ok=True)
            # The variables the file requires (${X:?}) and the one with no default
            # that must be a host:ip, so compose can read the whole file; the rest
            # keep their defaults. node-exporter itself takes only its listen address.
            required = sorted(set(re.findall(r"\$\{([A-Z_]+):\?", COMPOSE.read_text())))
            env = {k: "x" for k in required}
            env["GRAFANA_OIDC_HYDRA_HOST"] = "hydra.example.org:192.0.2.1"
            env["NODE_EXPORTER_LISTEN_ADDR"] = "127.0.0.1"
            project = f"obs-test-{uuid.uuid4().hex[:8]}"
            env["OBS_PREFIX"] = project
            (tree / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
            cmd = ["docker", "compose", "-p", project, "--project-directory", str(tree), "-f", str(tree / "docker-compose.yml")]
            try:
                r = subprocess.run(cmd + ["up", "-d", "--no-deps", "node-exporter"], capture_output=True, text=True, timeout=300)
                self.assertEqual(r.returncode, 0, r.stderr[-3000:])
                self.assertNotIn("error mounting", r.stderr)
            finally:
                subprocess.run(cmd + ["down", "-v"], capture_output=True, timeout=120)
            self.assertFalse((tree / TOPICS).exists(), "a bind source Docker had to make")


if __name__ == "__main__":
    unittest.main()
