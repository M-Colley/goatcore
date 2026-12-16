"""The mitigation play of ADR 1340 (`ops/ansible/mitigate.yml`).

The play reads one component's `mitigation:` stanza from a pin file and throws or
lifts its switch: `--tags mitigate-throw` or `--tags mitigate-lift`, never both, and
nothing without a tag. `firewall-close` runs `goat-mitigate-nft` with the stanza's
ports; `stop` stops and masks the named systemd unit until the lift or a reboot, and
`--tags mitigate-lift` unmasks and starts it. A
switch the play does not carry yet, a component without a stanza, an `exposure: none`
stanza or a missing variable stops the play before any host is changed.

The play runs on localhost with a stand-in for goat-mitigate-nft and for systemctl
that record their arguments; nothing on the machine changes. The switch itself is
proved in network namespaces by ops/ansible/roles/goat-mitigate/tests/netns-behavior.sh.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
PLAY = REPO / "ops" / "ansible" / "mitigate.yml"
needs_ansible = pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook not installed")

PINS = {
    "components": {
        "zenoh-router": {
            "owns_state": True,
            "rollback": "pin-revert",
            "mitigation": {
                "exposure": "partner",
                "switch": "firewall-close",
                "ports": ["7447/tcp", "7448/tcp"],
                "play": {"playbook": "mitigate.yml", "throw": ["mitigate-throw"], "lift": ["mitigate-lift"]},
                "degrades": "Open sessions to the router are cut.",
                "verify": "nft list table inet goat_mitigate | grep -q zenoh-router",
                "drill": None,
            },
        },
        "example-web": {
            "rollback": "pin-revert",
            "mitigation": {"exposure": "mesh", "switch": "stop", "service": "example-web.service"},
        },
        "republisher": {
            "rollback": "pin-revert",
            "mitigation": {"exposure": "mesh", "switch": "route-off", "route": "fed-out"},
        },
        "collector": {"rollback": "pin-revert", "mitigation": {"exposure": "none"}},
        "bare-port": {"rollback": "pin-revert",
                      "mitigation": {"exposure": "mesh", "switch": "firewall-close", "ports": [7447]}},
        "named-port": {"rollback": "pin-revert",
                       "mitigation": {"exposure": "mesh", "switch": "firewall-close", "ports": ["7447/tcp", "http/tcp"]}},
        "newline-port": {"rollback": "pin-revert",
                         "mitigation": {"exposure": "mesh", "switch": "firewall-close", "ports": ["7447/tcp\n"]}},
        "unstanza": {"rollback": "pin-revert"},
    }
}

STAND_IN = """#!/bin/sh
printf '%s\\n' "$(basename "$0") $*" >> "$GOAT_MITIGATE_TEST_LOG"
echo changed
"""


@pytest.fixture
def env(tmp_path):
    pins = tmp_path / "fleet-pins.yaml"
    pins.write_text(yaml.safe_dump(PINS))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("goat-mitigate-nft", "systemctl"):
        p = bindir / name
        p.write_text(STAND_IN)
        p.chmod(0o755)
    log = tmp_path / "calls.log"
    log.touch()
    return {"pins": pins, "bin": bindir, "log": log, "tmp": tmp_path}


def run(env, *extra, component="zenoh-router", hosts="localhost"):
    # target-a is a second name for this machine: a refusal must stop the play on a target
    # host as well as on localhost, where the stanza is read.
    cmd = ["ansible-playbook", "-i", "localhost,target-a,", "-c", "local", str(PLAY),
           "-e", f"goat_mitigate_pins_file={env['pins']}",
           "-e", f"goat_mitigate_nft_path={env['bin'] / 'goat-mitigate-nft'}",
           "-e", "goat_mitigate_install_nft=false",
           "-e", f"goat_mitigate_systemctl={env['bin'] / 'systemctl'}",
           "-e", "goat_mitigate_become=false"]
    if component is not None:
        cmd += ["-e", f"goat_mitigate_component={component}"]
    if hosts is not None:
        cmd += ["-e", f"goat_mitigate_hosts={hosts}"]
    cmd += list(extra)
    e = dict(os.environ, GOAT_MITIGATE_TEST_LOG=str(env["log"]), ANSIBLE_NOCOLOR="1")
    r = subprocess.run(cmd, capture_output=True, text=True, env=e, timeout=180)
    return r, env["log"].read_text().splitlines()


@needs_ansible
def test_throw_closes_the_stanzas_ports(env):
    r, calls = run(env, "--tags", "mitigate-throw")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["goat-mitigate-nft throw zenoh-router 7447/tcp 7448/tcp"]


@needs_ansible
def test_lift_removes_the_components_rules(env):
    r, calls = run(env, "--tags", "mitigate-lift")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["goat-mitigate-nft lift zenoh-router"]


@needs_ansible
def test_without_a_tag_nothing_runs(env):
    r, calls = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == []


@needs_ansible
def test_both_tags_at_once_are_refused(env):
    r, calls = run(env, "--tags", "mitigate-throw,mitigate-lift")
    assert r.returncode != 0
    assert "one of mitigate-throw or mitigate-lift" in r.stdout
    assert calls == []


@needs_ansible
def test_stop_switch_stops_then_starts_the_unit(env):
    r, calls = run(env, "--tags", "mitigate-throw", component="example-web")
    assert r.returncode == 0, r.stdout + r.stderr
    r, calls = run(env, "--tags", "mitigate-lift", component="example-web")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["systemctl mask --runtime --now example-web.service",
                     "systemctl unmask --runtime example-web.service",
                     "systemctl start example-web.service"]


@needs_ansible
@pytest.mark.parametrize("component, words", [
    ("republisher", "route-off"),
    ("collector", "exposure: none"),
    ("unstanza", "no mitigation: stanza"),
    ("not-a-component", "not in"),
    ("bare-port", "write each as <number>/tcp or <number>/udp"),
    ("named-port", "declares ports http/tcp"),
    ("newline-port", "write each as <number>/tcp or <number>/udp"),
])
def test_what_the_play_cannot_throw_stops_it(env, component, words):
    r, calls = run(env, "--tags", "mitigate-throw", component=component)
    assert r.returncode != 0
    assert words in r.stdout
    assert calls == []


@needs_ansible
@pytest.mark.parametrize("missing", ["component", "hosts"])
def test_a_missing_variable_stops_it(env, missing):
    kw = {missing: None}
    r, calls = run(env, "--tags", "mitigate-throw", **kw)
    assert r.returncode != 0
    assert f"goat_mitigate_{missing}" in r.stdout
    assert calls == []


@needs_ansible
def test_the_play_passes_syntax_check():
    r = subprocess.run(["ansible-playbook", "--syntax-check", "-i", "localhost,", str(PLAY)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


@needs_ansible
@pytest.mark.parametrize("component", ["named-port", "republisher", "collector"])
def test_a_refusal_stops_the_play_on_a_target_host_too(env, component):
    r, calls = run(env, "--tags", "mitigate-throw", component=component, hosts="target-a")
    assert r.returncode != 0
    assert calls == [], r.stdout


@needs_ansible
def test_a_good_stanza_throws_on_a_target_host(env):
    r, calls = run(env, "--tags", "mitigate-throw", hosts="target-a")
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == ["goat-mitigate-nft throw zenoh-router 7447/tcp 7448/tcp"]
