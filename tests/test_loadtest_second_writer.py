#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The load test's second audit writer (ops/ansible/zenoh-loadtest.yml) and its probe.

The play's own writer steps run here against a stand-in docker that answers the
image's labels and records every call, so both kinds of writer image are checked:
one with the label io.goat.audit-subscriber.cutover and one without. The probe
(ops/loadtest/probe-minio.sh) runs against a stand-in mc.

Run: python3 -m pytest tests/test_loadtest_second_writer.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO = Path(__file__).resolve().parents[1]
PLAY = REPO / "ops/ansible/zenoh-loadtest.yml"
PROBE = REPO / "ops/loadtest/probe-minio.sh"
# The steps that choose, configure and start the second writer. The others change
# the router and the object store.
STEPS = ("Loadtest subscriber", "Ensure loadtest audit-subscriber", "Render loadtest audit-subscriber",
         "Start the loadtest writer", "Bring up loadtest audit-subscriber")
V2 = {"io.goat.audit-subscriber.cutover": "v2"}


class Unsafe(str):
    """A `!unsafe` scalar, kept as one when the play is written back."""


class Loader(yaml.SafeLoader):
    pass


class Dumper(yaml.SafeDumper):
    pass


Loader.add_constructor("!unsafe", lambda ldr, node: Unsafe(ldr.construct_scalar(node)))
Dumper.add_representer(Unsafe, lambda dmp, data: dmp.represent_scalar("!unsafe", str(data)))


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
class SecondWriter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dir = self.tmp / "writer"
        self.ca = self.tmp / "ca.crt"
        self.ca.write_text("a CA\n")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        executable(bindir / "docker", f"""#!/bin/sh
echo "$*" >> {self.tmp}/calls
case "$*" in
  "image inspect"*) cat {self.tmp}/labels ;;
  *--initialize-state-after*) echo '{{}}' > "$(sed -n 's/^ *- "\\(.*\\):\\/state"$/\\1/p' docker-compose.yml)/watermark.json" ;;
esac
""")

    def run_play(self, labels, **site):
        play = yaml.load(PLAY.read_text(), Loader)[0]
        tasks = [t for t in play["tasks"] if t["name"].startswith(STEPS)]
        self.assertEqual({s for s in STEPS if any(t["name"].startswith(s) for t in tasks)}, set(STEPS))
        for task in tasks:
            if task["name"] == "Ensure loadtest audit-subscriber state dir":
                args = task["ansible.builtin.file"]
                # Only root can give a directory to the writer's user.
                self.assertEqual((args.pop("owner"), args.pop("group"), args["mode"]), ("65532", "65532", "0700"))
        play.update(hosts="site", become=False, gather_facts=False, tasks=tasks)
        play["vars"].update(loadtest_audit_dir=str(self.dir))
        (self.tmp / "play.yml").write_text(yaml.dump([play], Dumper=Dumper))
        host = {"ansible_connection": "local", "site_id": "zagros", "audit_subscriber_image": "example/writer:1",
                "audit_subscriber_zenoh_endpoint": "tls/router:7447", "minio_client_ca_path": str(self.ca),
                "minio_s3_endpoint": "https://storage.zagros.lan:9000", **site}
        (self.tmp / "inv.yml").write_text(yaml.safe_dump({"all": {"children": {"site": {
            "hosts": {"core": None}, "vars": {k: v for k, v in host.items() if v is not None}}}}}))
        (self.tmp / "labels").write_text(json.dumps(labels) + "\n")
        (self.tmp / "calls").write_text("")
        env = dict(os.environ, PATH=f"{self.tmp}/bin:{os.environ['PATH']}", LOADTEST_S3_ACCESS_KEY="a",
                   LOADTEST_S3_SECRET_KEY="b", ANSIBLE_LOCALHOST_WARNING="false", LC_ALL="C.UTF-8")
        done = subprocess.run(["ansible-playbook", "-i", str(self.tmp / "inv.yml"), str(self.tmp / "play.yml")],
                              cwd=self.tmp, env=env, capture_output=True, text=True, check=False)
        self.out = " ".join((done.stdout + done.stderr).split())
        self.calls = (self.tmp / "calls").read_text()
        return done.returncode

    def service(self):
        return yaml.safe_load((self.dir / "docker-compose.yml").read_text())["services"]["audit-subscriber-loadtest"]

    def refused(self, *words):
        for word in words:
            self.assertIn(word, self.out)
        self.assertFalse(self.dir.exists(), "a refusal changes nothing on the host")
        self.assertNotIn("compose", self.calls)

    def test_the_metadata_only_writer_gets_its_settings(self):
        self.assertEqual(self.run_play(V2), 0, getattr(self, "out", ""))
        svc = self.service()
        env = svc["environment"]
        self.assertEqual(env["AUDIT_SUBSCRIBER_RECEIVING_SITE"], "zagros")
        self.assertEqual(env["AUDIT_SUBSCRIBER_STATE_DIR"], "/state")
        self.assertEqual(env["AUDIT_SUBSCRIBER_S3_CA_BUNDLE"], "/storage-ca/ca.crt")
        self.assertEqual(env["AUDIT_SUBSCRIBER_S3_ENDPOINT"], "https://storage.zagros.lan:9000")
        self.assertIn(f"{self.dir}/state/core-loadtest:/state", svc["volumes"])
        self.assertIn(f"{self.ca}:/storage-ca/ca.crt:ro", svc["volumes"])
        self.assertEqual(svc["stop_grace_period"], "70s")

    def test_the_key_sequence_starts_once_and_before_the_writer(self):
        self.assertEqual(self.run_play(V2), 0, getattr(self, "out", ""))
        self.assertLess(self.calls.index("--initialize-state-after 0"), self.calls.index("compose up -d"))
        self.assertEqual(self.run_play(V2), 0, self.out)
        self.assertNotIn("--initialize-state-after", self.calls)

    def test_an_image_without_the_label_runs_as_before(self):
        self.assertEqual(self.run_play(None, audit_subscriber_s3_endpoint="http://192.0.2.10:9000"), 0,
                         getattr(self, "out", ""))
        svc = self.service()
        self.assertFalse([k for k in svc["environment"] if k.endswith(("_RECEIVING_SITE", "_STATE_DIR", "_CA_BUNDLE"))])
        self.assertEqual(len(svc["volumes"]), 2)
        self.assertNotIn("stop_grace_period", svc)
        self.assertFalse((self.dir / "state").exists())
        self.assertNotIn("--initialize-state-after", self.calls)

    def test_the_site_names_the_second_writer(self):
        self.assertEqual(self.run_play(V2, loadtest_audit_subscriber_id="zagros-second"), 0, getattr(self, "out", ""))
        self.assertEqual(self.service()["environment"]["AUDIT_SUBSCRIBER_ID"], "zagros-second")

    def test_another_writer_id_starts_its_own_sequence(self):
        self.assertEqual(self.run_play(V2), 0, getattr(self, "out", ""))
        self.assertEqual(self.run_play(V2, loadtest_audit_subscriber_id="second"), 0, self.out)
        self.assertIn("--initialize-state-after 0", self.calls)
        self.assertEqual(sorted(p.name for p in (self.dir / "state").iterdir()), ["core-loadtest", "second"])

    def test_an_id_the_metadata_only_writer_would_refuse_is_refused_first(self):
        self.assertNotEqual(self.run_play(V2, loadtest_audit_subscriber_id="core.zagros.lan-loadtest"), 0)
        self.refused("core.zagros.lan-loadtest", "loadtest_audit_subscriber_id")
        self.assertEqual(self.run_play(None, loadtest_audit_subscriber_id="core.zagros.lan-loadtest"), 0, self.out)

    def test_the_metadata_only_writer_is_refused_without_https(self):
        self.assertNotEqual(self.run_play(V2, audit_subscriber_s3_endpoint="http://192.0.2.10:9000"), 0)
        self.refused("http://192.0.2.10:9000", "docs/operations/audit-replay-cutover.md")

    def test_the_metadata_only_writer_is_refused_without_the_storage_ca(self):
        self.ca.unlink()
        self.assertNotEqual(self.run_play(V2), 0)
        self.refused(str(self.ca), "docs/operations/audit-replay-cutover.md")

    def test_no_store_endpoint_is_refused_for_either_image(self):
        for labels in (V2, None):
            with self.subTest(labels=labels):
                self.assertNotEqual(self.run_play(labels, minio_s3_endpoint=None), 0)
                self.refused("No object store endpoint")


@unittest.skipUnless(shutil.which("jq"), "jq is not installed")
class Probe(unittest.TestCase):
    def probe(self, records, stored):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "ls").write_text(json.dumps({"type": "file", "key": "w/1.ndjson", "lastModified": stored}) + "\n")
            (tmp / "cat").write_text("".join(json.dumps(r) + "\n" for r in records))
            executable(tmp / "mc", f'#!/bin/sh\ncat {tmp}/"$1"\n')
            done = subprocess.run(["bash", str(PROBE), "run1", "2"], capture_output=True, text=True, check=False,
                                  env=dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}"))
        self.assertEqual(done.returncode, 0, done.stderr)
        return [json.loads(line) for line in done.stdout.splitlines()]

    def test_the_delay_runs_from_the_records_time_to_the_objects(self):
        records = [{"key_expr": "loadtest/run1/1", "ts": "2026-06-03T10:00:00.250Z"},
                   {"key_expr": "loadtest/run1/2", "ts": "2026-06-03T10:00:01.750Z"},
                   {"key_expr": "loadtest/other/3", "ts": "2026-06-03T10:00:01.750Z"}]
        for stored in ("2026-06-03T10:00:02.5Z", "2026-06-03T12:00:02.500000000+02:00", "2026-06-03T05:30:02.5-04:30"):
            with self.subTest(stored=stored):
                *lags, total = self.probe(records, stored)
                self.assertEqual([(r["seq"], r["lag_ns"]) for r in lags], [(1, 2_250_000_000), (2, 750_000_000)])
                self.assertEqual((total["stored_distinct"], total["completeness"]), (2, 1.0))

    def test_a_time_it_cannot_read_gives_no_delay(self):
        good = {"key_expr": "loadtest/run1/1", "ts": "2026-06-03T10:00:00.250Z"}
        for bad in ({"ts": "03/06/2026 10:00"}, {"ts": 1780480800}, {}):
            with self.subTest(bad=bad):
                *lags, total = self.probe([good, {"key_expr": "loadtest/run1/2", **bad}], "2026-06-03T10:00:02.5Z")
                self.assertEqual([r["seq"] for r in lags], [1])
                self.assertEqual((total["stored_distinct"], total["unreadable_times"]), (2, 1))
        (total,) = self.probe([good], "yesterday")
        self.assertEqual((total["stored_distinct"], total["unreadable_times"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
