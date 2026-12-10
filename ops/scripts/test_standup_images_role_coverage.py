#!/usr/bin/env python3
"""The goatlite pre-pull list names every image a goatlite's plays run
(docs/design/goatlite.md §11, measure 2).

`standup-images.py --preset lite` is what a prepared VM image, a site bundle and the
local-registry recipe carry onto a site with no route out. An image a play runs that
is not on it is fetched from the internet on the first run, or the run stops.

The plays a goatlite runs are recorded in
crates/goatbuilder/tests/fixtures/goatlite-plays.golden.json (held current by
crates/goatbuilder/tests/goatlite_plays_unchanged.rs from the goatbuilder plan).

1. The images a goatlite runs from a role default, a template `default()` or
   group_vars/all.yml, and not from the pin table, are listed: the NetBird dashboard,
   grant-keyd, spiffe-helper, CoreDNS, Ory Hydra, Ory Kratos and Traefik.
2. Every digest-pinned `*_image` default of a role those plays reach is listed,
   unless a pin of the table governs that variable.
3. The play record exists and names plays for both profiles.
"""
import json
import os
import re
import subprocess
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
ANSIBLE = os.path.join(REPO, "ops", "ansible")
PLAYS = os.path.join(REPO, "crates", "goatbuilder", "tests", "fixtures", "goatlite-plays.golden.json")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")

# The repositories a goatlite ran on the lab box that the list did not name.
ROLE_IMAGES = ("netbirdio/dashboard", "/grant-keyd", "ghcr.io/spiffe/spiffe-helper", "coredns/coredns",
               "/goat-ory-hydra-fips", "/goat-ory-kratos-fips", "traefik")


def listed():
    o = subprocess.run([sys.executable, os.path.join(HERE, "standup-images.py"), "--preset", "lite"],
                       capture_output=True, text=True, cwd=REPO)
    if o.returncode != 0:
        raise AssertionError("standup-images.py --preset lite: rc %d: %s" % (o.returncode, o.stderr))
    return [line for line in o.stdout.splitlines() if line]


def repo_of(ref):
    name = ref.split("@", 1)[0]
    head, _, tail = name.rpartition(":")
    return head if head and "/" not in tail else name


def roles_of_plays():
    """The roles named in a `roles:` list of the recorded plays (and of the plays
    they import): the roles a goatlite runs for certain."""
    with open(PLAYS, encoding="utf-8") as fh:
        plays = json.load(fh)
    todo = sorted({p for ps in plays.values() for p in ps})
    seen, roles = set(), set()
    while todo:
        pb = todo.pop()
        if pb in seen:
            continue
        seen.add(pb)
        with open(os.path.join(ANSIBLE, pb), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or []
        for play in doc:
            if play.get("ansible.builtin.import_playbook") or play.get("import_playbook"):
                todo.append(play.get("ansible.builtin.import_playbook") or play.get("import_playbook"))
            for r in play.get("roles") or []:
                roles.add(r if isinstance(r, str) else (r.get("role") or r.get("name")))
    return roles


class RoleImagesListed(unittest.TestCase):
    def test_the_images_the_lab_found_missing_are_listed(self):
        refs = listed()
        for want in ROLE_IMAGES:
            hits = [r for r in refs if repo_of(r) == want or repo_of(r).endswith(want)]
            self.assertTrue(hits, "%s: a goatlite runs it and the list does not name it" % want)
            for r in hits:
                self.assertRegex(r, DIGEST, "%s is listed by digest" % r)

    def test_every_digest_pinned_role_default_of_the_plays_is_listed(self):
        refs = set(listed())
        with open(os.path.join(REPO, "ops", "pins", "fleet-pins.yaml"), encoding="utf-8") as fh:
            pin_vars = {c.get("var") for c in (yaml.safe_load(fh)["components"] or {}).values() if c.get("var")}
        missing = []
        for role in sorted(roles_of_plays()):
            path = os.path.join(ANSIBLE, "roles", role, "defaults", "main.yml")
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as fh:
                defaults = yaml.safe_load(fh) or {}
            for k, v in defaults.items():
                if k.endswith("_image") and k not in pin_vars and isinstance(v, str) and DIGEST.search(v) \
                        and "{{" not in v and v not in refs:
                    missing.append("%s %s=%s" % (role, k, v))
        self.assertEqual(missing, [])

    def test_the_play_record_names_both_profiles(self):
        with open(PLAYS, encoding="utf-8") as fh:
            plays = json.load(fh)
        self.assertEqual(sorted(plays), ["internet", "lan"])
        for profile, names in plays.items():
            self.assertIn("site-bootstrap.yml", names, profile)
            for n in names:
                self.assertTrue(os.path.isfile(os.path.join(ANSIBLE, n)), "%s: %s" % (profile, n))


if __name__ == "__main__":
    unittest.main()
