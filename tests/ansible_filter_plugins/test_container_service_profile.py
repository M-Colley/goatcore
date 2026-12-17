#!/usr/bin/env python3
"""Tests for the container service profile filters: they write exactly the
settings docs/design/container-service-profiles.md fixes, and refuse to write a
weaker profile.

    python3 -m pytest -q tests/ansible_filter_plugins/test_container_service_profile.py
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILTERS = ROOT / "ops" / "ansible" / "filter_plugins"
spec = importlib.util.spec_from_file_location("container_service_profile", FILTERS / "container_service_profile.py")
csp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(csp)

PROFILE = csp.container_service_profile
PIDS = csp.container_service_profile_pids


def test_settings_are_the_documented_keys_in_order():
    assert PROFILE("web").split("\n") == [
        '    cap_drop: ["ALL"]',
        '    security_opt: ["no-new-privileges:true"]',
        "    read_only: true",
        '    tmpfs: ["/tmp"]',
    ]


def test_a_capability_added_back_is_written_after_cap_drop_and_only_then():
    lines = PROFILE("probe", cap_add=["NET_RAW"]).split("\n")
    assert lines[0] == '    cap_drop: ["ALL"]'
    assert lines[1] == '    cap_add: ["NET_RAW"]'
    assert "cap_add" not in PROFILE("web", cap_add=[])
    assert "cap_add" not in PROFILE("web", cap_add=None)


def test_every_linux_capability_is_accepted_with_or_without_its_prefix():
    for cap in sorted(csp.CAPABILITIES):
        assert f'cap_add: ["{cap}"]' in PROFILE("x", cap_add=[cap])
        assert f'cap_add: ["CAP_{cap}"]' in PROFILE("x", cap_add=[f"CAP_{cap}"])
    assert len(csp.CAPABILITIES) == 41


def test_a_repeated_capability_is_written_once():
    assert '    cap_add: ["NET_RAW", "CHOWN"]' in PROFILE("x", cap_add=["NET_RAW", "CHOWN", "NET_RAW"])


def test_a_path_written_outside_the_volumes_gets_its_own_tmpfs_after_tmp():
    assert '    tmpfs: ["/tmp", "/var/cache/app"]' in PROFILE("web", tmpfs=["/var/cache/app/", "/tmp"])
    assert '    tmpfs: ["/tmp"]' in PROFILE("web", tmpfs=[])


@pytest.mark.parametrize("bad", ["/run", ["run"], ["/"], ["/a/../etc"], ["/a b"], ["//"], ["/var//cache"], ["/."], ["/./"], ["/a/./b"], ["/a/.."], [None]])
def test_a_tmpfs_entry_that_is_not_an_absolute_path_is_refused(bad):
    with pytest.raises(csp.ServiceProfileError):
        PROFILE("web", tmpfs=bad)


def test_indent_is_honoured():
    assert PROFILE("web", indent=6).startswith('      cap_drop: ["ALL"]')
    assert PIDS("web", {"web": 128}, indent=8) == "        pids: 128"


@pytest.mark.parametrize("bad", [["ALL"], ["CAP_ALL"], ["net_raw"], ["NET RAW"], "NET_RAW", [""], [1],
                                 ["NET_RAWW"], ["SYS_EVERYTHING"], ["CAP_"], [None]])
def test_cap_add_that_is_not_one_named_capability_is_refused(bad):
    with pytest.raises(csp.ServiceProfileError):
        PROFILE("web", cap_add=bad)


def test_pids_line_comes_from_the_role_map():
    assert PIDS("web", {"web": 128, "db": 512}) == "          pids: 128"
    assert PIDS("db", {"web": 128, "db": "512"}) == "          pids: 512"


def test_a_service_missing_from_the_map_is_refused():
    with pytest.raises(csp.ServiceProfileError, match="no entry"):
        PIDS("web", {"db": 512})


@pytest.mark.parametrize("value", [127, 0, -1, "64"])
def test_a_limit_below_the_floor_is_refused(value):
    with pytest.raises(csp.ServiceProfileError, match="below the floor"):
        PIDS("web", {"web": value})


@pytest.mark.parametrize("value", [True, None, "lots", 128.5, "128k"])
def test_a_limit_that_is_not_an_integer_is_refused(value):
    with pytest.raises(csp.ServiceProfileError, match="integer"):
        PIDS("web", {"web": value})


@pytest.mark.parametrize("table", [None, [128], "web=128"])
def test_a_map_that_is_not_a_mapping_is_refused(table):
    with pytest.raises(csp.ServiceProfileError):
        PIDS("web", table)


@pytest.mark.parametrize("name", ["", "  ", None, 3])
def test_a_service_name_is_required(name):
    with pytest.raises(csp.ServiceProfileError):
        PROFILE(name)
    with pytest.raises(csp.ServiceProfileError):
        PIDS(name, {"web": 128})


def test_the_filters_are_registered_under_their_documented_names():
    assert set(csp.FilterModule().filters()) == {"container_service_profile", "container_service_profile_pids"}
