# SPDX-License-Identifier: Apache-2.0
"""ops/ci/check-mitigation-stanzas.py: every component declares how its exposure is removed (ADR 1340 decision 1)."""
import importlib.util
import os
import pathlib
import subprocess
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_mitigation_stanzas", ROOT / "ops/ci/check-mitigation-stanzas.py")
CMS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CMS)

PLAY = """
- hosts: all
  tasks:
    - name: throw
      ansible.builtin.debug: {msg: throw}
      tags: [mitigate-throw]
    - name: lift
      ansible.builtin.debug: {msg: lift}
      tags:
        - mitigate-lift
"""

GOOD = """
      exposure: mesh
      switch: firewall-close
      ports: [7447/tcp]
      play:
        playbook: mitigate.yml
        throw: [mitigate-throw]
        lift: [mitigate-lift]
      degrades: Peers on the mesh cannot reach the router.
      verify: nft list ruleset | grep -q goat-mitigate
      drill: null
"""


def repo(tmp_path, components, play=PLAY, deploy=None):
    (tmp_path / "ops/pins").mkdir(parents=True)
    (tmp_path / "ops/ansible").mkdir(parents=True)
    (tmp_path / "ops/ansible/mitigate.yml").write_text(textwrap.dedent(play))
    if deploy:
        (tmp_path / "ops/ansible" / deploy).write_text("- hosts: all\n")
    body = "goatnets: {}\ncomponents:\n"
    for name, stanza in components.items():
        body += f"  {name}:\n    rollback: pin-revert\n"
        if deploy:
            body += f"    deploy_playbook: {deploy}\n"
        if stanza is not None:
            body += "    mitigation:\n" + textwrap.indent(textwrap.dedent(stanza).strip("\n"), "      ") + "\n"
    (tmp_path / "ops/pins/fleet-pins.yaml").write_text(body)
    return tmp_path


def kinds(tmp_path):
    return sorted({f.kind for f in CMS.findings(str(tmp_path))})


def test_a_complete_stanza_reports_only_its_missing_drill(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD})
    assert kinds(tmp_path) == ["no-drill"]


def test_exposure_none_alone_is_complete(tmp_path):
    repo(tmp_path, {"offline-tool": "exposure: none"})
    assert CMS.findings(str(tmp_path)) == []


def test_exposure_none_with_other_fields_is_reported(tmp_path):
    repo(tmp_path, {"offline-tool": "exposure: none\nswitch: stop\nservice: x"})
    assert kinds(tmp_path) == ["unknown-field"]


def test_a_component_with_no_stanza_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": None})
    assert kinds(tmp_path) == ["missing-stanza"]


def test_a_missing_field_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("      degrades: Peers on the mesh cannot reach the router.\n", "")})
    assert "missing-field" in kinds(tmp_path)


def test_values_outside_the_lists_are_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("exposure: mesh", "exposure: internet").replace("switch: firewall-close", "switch: unplug")})
    assert {"bad-exposure", "bad-switch"} <= set(kinds(tmp_path))


def test_a_switch_without_its_argument_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("      ports: [7447/tcp]\n", "")})
    assert "missing-switch-argument" in kinds(tmp_path)


def test_each_switch_takes_its_own_argument(tmp_path):
    stop = GOOD.replace("switch: firewall-close", "switch: stop").replace("ports: [7447/tcp]", "service: goat-zenoh-router")
    repo(tmp_path, {"zenoh-router": stop})
    assert kinds(tmp_path) == ["no-drill"]


def test_a_play_that_does_not_exist_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("playbook: mitigate.yml", "playbook: nowhere.yml")})
    assert "missing-play" in kinds(tmp_path)


def test_a_tag_not_in_the_play_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("lift: [mitigate-lift]", "lift: [mitigate-undo]")})
    assert "missing-tag" in kinds(tmp_path)


def test_a_playbook_outside_ops_ansible_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("playbook: mitigate.yml", "playbook: ../pins/fleet-pins.yaml")})
    assert "missing-play" in kinds(tmp_path)


def test_an_absolute_playbook_path_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD})
    absolute = str(tmp_path / "ops/ansible/mitigate.yml")
    repo_again = tmp_path / "again"
    repo(repo_again, {"zenoh-router": GOOD.replace("playbook: mitigate.yml", f"playbook: {absolute}")})
    assert "missing-play" in kinds(repo_again)


def test_a_drill_record_that_does_not_exist_is_reported(tmp_path):
    repo(tmp_path, {"zenoh-router": GOOD.replace("drill: null", "drill: ops/release/drills/none.yaml")})
    assert "missing-drill-record" in kinds(tmp_path)


def _git(tmp_path, *args, when):
    env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
    subprocess.run(["git", "-C", str(tmp_path), *args], check=True, env=env, capture_output=True)


def _drilled(tmp_path, finished_at):
    stanza = GOOD.replace("drill: null", "drill: ops/release/drills/zenoh-router.yaml")
    repo(tmp_path, {"zenoh-router": stanza}, deploy="zenoh-deploy.yml")
    (tmp_path / "ops/release/drills").mkdir(parents=True)
    (tmp_path / "ops/release/drills/zenoh-router.yaml").write_text(f"component: zenoh-router\nfinished_at: '{finished_at}'\n")
    _git(tmp_path, "init", "-q", when="2026-12-01T00:00:00Z")
    _git(tmp_path, "add", "-A", when="2026-12-01T00:00:00Z")
    _git(tmp_path, "commit", "-q", "--no-gpg-sign", "-m", "base", when="2026-12-01T00:00:00Z")


def test_a_drill_newer_than_the_stanza_and_the_deploy_play_passes(tmp_path):
    _drilled(tmp_path, "2026-12-02T00:00:00Z")
    assert CMS.findings(str(tmp_path)) == []


def test_a_drill_older_than_the_stanza_is_reported(tmp_path):
    _drilled(tmp_path, "2026-11-30T00:00:00Z")
    assert kinds(tmp_path) == ["stale-drill"]


def test_a_change_to_the_deploy_play_after_the_drill_makes_it_stale(tmp_path):
    _drilled(tmp_path, "2026-12-02T00:00:00Z")
    (tmp_path / "ops/ansible/zenoh-deploy.yml").write_text("- hosts: all\n  gather_facts: false\n")
    _git(tmp_path, "commit", "-qam", "play", "--no-gpg-sign", when="2026-12-03T00:00:00Z")
    assert kinds(tmp_path) == ["stale-drill"]


def test_a_change_to_another_component_does_not_make_the_drill_stale(tmp_path):
    _drilled(tmp_path, "2026-12-02T00:00:00Z")
    pins = tmp_path / "ops/pins/fleet-pins.yaml"
    pins.write_text(pins.read_text() + "  other:\n    rollback: pin-revert\n    mitigation:\n      exposure: none\n")
    _git(tmp_path, "commit", "-qam", "other", "--no-gpg-sign", when="2026-12-03T00:00:00Z")
    assert CMS.findings(str(tmp_path)) == []


def test_writing_the_drill_record_after_the_drill_does_not_make_it_stale(tmp_path):
    # The real order: the stanza lands with drill: null; the drill runs; the tool then
    # writes the record and the drill: line in one commit, after finished_at.
    repo(tmp_path, {"zenoh-router": GOOD}, deploy="zenoh-deploy.yml")
    _git(tmp_path, "init", "-q", when="2026-12-01T00:00:00Z")
    _git(tmp_path, "add", "-A", when="2026-12-01T00:00:00Z")
    _git(tmp_path, "commit", "-q", "--no-gpg-sign", "-m", "stanza", when="2026-12-01T00:00:00Z")
    pins = tmp_path / "ops/pins/fleet-pins.yaml"
    pins.write_text(pins.read_text().replace("drill: null", "drill: ops/release/drills/zenoh-router.yaml"))
    (tmp_path / "ops/release/drills").mkdir(parents=True)
    (tmp_path / "ops/release/drills/zenoh-router.yaml").write_text("component: zenoh-router\nfinished_at: '2026-12-02T00:00:00Z'\n")
    _git(tmp_path, "add", "-A", when="2026-12-02T00:05:00Z")
    _git(tmp_path, "commit", "-q", "--no-gpg-sign", "-m", "drill", when="2026-12-02T00:05:00Z")
    assert CMS.findings(str(tmp_path)) == []


def test_a_change_to_the_stanza_after_the_drill_makes_it_stale(tmp_path):
    _drilled(tmp_path, "2026-12-02T00:00:00Z")
    pins = tmp_path / "ops/pins/fleet-pins.yaml"
    pins.write_text(pins.read_text().replace("ports: [7447/tcp]", "ports: [7447/tcp, 7448/udp]"))
    _git(tmp_path, "commit", "-qam", "ports", "--no-gpg-sign", when="2026-12-03T00:00:00Z")
    assert kinds(tmp_path) == ["stale-drill"]


def test_report_only_exits_zero_and_strict_refuses(tmp_path, capsys):
    repo(tmp_path, {"zenoh-router": None})
    assert CMS.main(["--repo", str(tmp_path)]) == 0
    assert "zenoh-router" in capsys.readouterr().out
    assert CMS.main(["--repo", str(tmp_path), "--strict"]) == 1


def test_an_unreadable_pin_table_exits_two(tmp_path):
    assert CMS.main(["--repo", str(tmp_path)]) == 2


def test_the_repository_reads_without_error():
    assert CMS.main(["--repo", str(ROOT)]) == 0
