"""site-rathole-client.yml replaces a binary that does not run and fails on a dead tunnel unit (#1798)."""
from pathlib import Path

import yaml

PLAY = Path(__file__).resolve().parent.parent / "ops/ansible/site-rathole-client.yml"


def tasks():
    play = yaml.safe_load(PLAY.read_text())[0]
    return {t.get("name", ""): t for t in play["tasks"]}


def test_a_binary_that_does_not_execute_is_reinstalled():
    t = tasks()
    probe = t["Check the installed rathole executes on this host"]
    assert probe["ansible.builtin.command"].endswith("--version")
    install = t["Install rathole"]
    assert "rathole_runs.rc" in install["when"], "install must not be gated on the file existing alone"
    assert install.get("notify") == "Restart rathole clients"


def test_every_unit_must_be_active_before_the_play_reports():
    names = list(tasks())
    assert "Run pending rathole restarts before checking the units" in names
    wait = tasks()["Wait for every rathole-client unit to be active"]
    assert "systemctl is-active rathole-client@" in wait["ansible.builtin.command"]
    assert wait["until"] == "rathole_unit_active.stdout == 'active'"
    assert "failed_when" not in wait, "a unit that never becomes active must fail the play"
    assert names.index("Wait for every rathole-client unit to be active") < names.index("Report the tunnels")
