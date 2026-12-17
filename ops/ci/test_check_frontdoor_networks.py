"""check-frontdoor-networks.py refuses each way a service can share a network or publish a port.

Run: python3 -m pytest -q ops/ci/test_check_frontdoor_networks.py
"""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check", HERE / "check-frontdoor-networks.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

RECORD = {
    "range": "192.168.224.0/20",
    "networks": {
        "fd-web": {"subnet": "192.168.224.0/28", "members": ["traefik", "web"]},
        "pair-api--web": {"subnet": "192.168.224.16/28", "members": ["web", "api"]},
        "fd-api": {"subnet": "192.168.224.32/28", "members": ["traefik", "api"]},
        "egress-api": {"subnet": "192.168.224.48/28", "egress": True, "members": ["api"]},
    },
    "mgmt": {"members": ["traefik"]},
    "published": {"traefik": [{"port": "0.0.0.0:443:443", "why": "the front door"}]},
}

COMPOSE = {
    "services": {
        "traefik": {"ports": ["0.0.0.0:443:443"], "networks": ["mgmt", "fd-web", "fd-api"]},
        "web": {"networks": ["fd-web", "pair-api--web"]},
        "api": {"networks": ["fd-api", "pair-api--web", "egress-api"]},
        "helper": {"network_mode": "none"},
    },
    "networks": {
        "mgmt": {"name": "mgmt"},
        "fd-web": {"name": "fd-web", "internal": True, "ipam": {"config": [{"subnet": "192.168.224.0/28"}]}},
        "pair-api--web": {"name": "pair-api--web", "internal": True,
                          "ipam": {"config": [{"subnet": "192.168.224.16/28"}]}},
        "fd-api": {"name": "fd-api", "internal": True, "ipam": {"config": [{"subnet": "192.168.224.32/28"}]}},
        "egress-api": {"name": "egress-api", "ipam": {"config": [{"subnet": "192.168.224.48/28"}]}},
    },
}


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path
    (root / "ops/compose/mgmt-host").mkdir(parents=True)
    (root / "ops/ansible/templates").mkdir(parents=True)
    monkeypatch.setattr(check, "ROOT", root)
    monkeypatch.setattr(check, "MGMT_HOST", root / "ops/compose/mgmt-host")

    def run(compose=None, record=None, extra: dict[str, dict] | None = None):
        (root / "ops/compose/mgmt-host/docker-compose.yml").write_text(yaml.safe_dump(compose or COMPOSE))
        for rel, doc in (extra or {}).items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(yaml.safe_dump(doc))
        rec = record or RECORD
        return check.check(rec, check.candidate_files(rec))

    return run


def edited(fn):
    c = copy.deepcopy(COMPOSE)
    fn(c)
    return c


def test_the_clean_shape_passes(tree):
    assert tree() == []


def test_a_published_port_fails(tree):
    errs = tree(edited(lambda c: c["services"]["web"].update(ports=["127.0.0.1:3000:80"])))
    assert any("web publishes" in e for e in errs), errs


def test_joining_another_services_network_fails(tree):
    errs = tree(edited(lambda c: c["services"]["web"]["networks"].append("fd-api")))
    assert any("web joins fd-api, which does not name it" in e for e in errs), errs


def test_joining_mgmt_fails(tree):
    errs = tree(edited(lambda c: c["services"]["web"]["networks"].append("mgmt")))
    assert any("web joins mgmt" in e for e in errs), errs


def test_a_network_the_list_does_not_hold_fails(tree):
    def add(c):
        c["services"]["web"]["networks"].append("pair-other--web")
        c["networks"]["pair-other--web"] = {"name": "pair-other--web", "internal": True}
    errs = tree(edited(add))
    assert any("pair-other--web, which ops/ci/frontdoor-networks.yaml does not list" in e for e in errs), errs


def test_a_service_on_the_default_network_fails(tree):
    errs = tree(edited(lambda c: c["services"].update(stray={"image": "busybox"})))
    assert any("stray names no networks" in e for e in errs), errs


def test_a_non_internal_front_door_network_fails(tree):
    errs = tree(edited(lambda c: c["networks"]["fd-web"].pop("internal")))
    assert any("fd-web must be internal: true" in e for e in errs), errs


def test_an_internal_egress_bridge_fails(tree):
    errs = tree(edited(lambda c: c["networks"]["egress-api"].update(internal=True)))
    assert any("egress-api must not be internal" in e for e in errs), errs


def test_a_wrong_subnet_fails(tree):
    errs = tree(edited(lambda c: c["networks"]["fd-web"].update(ipam={"config": [{"subnet": "172.30.0.0/28"}]})))
    assert any("fd-web has subnet" in e for e in errs), errs


def test_a_member_that_does_not_join_fails(tree):
    errs = tree(edited(lambda c: c["services"]["web"]["networks"].remove("pair-api--web")))
    assert any("pair-api--web: names web" in e for e in errs), errs


def test_a_declared_network_needs_no_members_yet(tree):
    rec = copy.deepcopy(RECORD)
    rec["networks"]["pair-api--web"]["state"] = "declared"
    assert tree(edited(lambda c: c["services"]["web"]["networks"].remove("pair-api--web")), record=rec) == []


def test_overlapping_subnets_fail(tree):
    rec = copy.deepcopy(RECORD)
    rec["networks"]["fd-api"]["subnet"] = "192.168.224.0/28"
    errs = tree(record=rec)
    assert any("overlaps" in e for e in errs), errs


def test_a_pair_network_named_out_of_order_fails(tree):
    rec = copy.deepcopy(RECORD)
    rec["networks"]["pair-web--api"] = rec["networks"].pop("pair-api--web")
    errs = tree(record=rec)
    assert any("pair-web--api: a pair network is named" in e for e in errs), errs


def test_a_role_file_on_mgmt_must_be_listed(tree):
    role = "ops/ansible/roles/thing/templates/docker-compose.yml.j2"
    doc = {"services": {"thing": {"networks": ["mgmt"]}},
           "networks": {"mgmt": {"external": True, "name": "mgmt"}}}
    errs = tree(extra={role: doc})
    assert any(e.startswith(role) and "joins mgmt" in e for e in errs), errs
    rec = copy.deepcopy(RECORD)
    rec["files_not_yet_moved"] = [role]
    assert tree(record=rec, extra={role: doc}) == []


def test_a_listed_role_file_that_left_mgmt_must_come_off_the_list(tree):
    role = "ops/ansible/roles/thing/templates/docker-compose.yml.j2"
    doc = {"services": {"thing": {"network_mode": "none"}}}
    rec = copy.deepcopy(RECORD)
    rec["files_not_yet_moved"] = [role]
    errs = tree(record=rec, extra={role: doc})
    assert any("take it off files_not_yet_moved" in e for e in errs), errs


def test_the_tree_passes():
    record = yaml.safe_load(check.RECORD.read_text())
    assert check.check(record, check.candidate_files(record)) == []


def test_a_line_that_is_only_an_expression_is_set_aside(tmp_path, monkeypatch):
    # A filter that writes whole service keys, beside the else arm it replaces.
    monkeypatch.setattr(check, "ROOT", tmp_path)
    t = tmp_path / "ops/ansible/roles/thing/templates/docker-compose.yml.j2"
    t.parent.mkdir(parents=True)
    t.write_text(
        "services:\n"
        "  thing:\n"
        "    image: x\n"
        "{% if thing_service_profile | bool %}\n"
        "{{ 'thing' | container_service_profile }}\n"
        "{% else %}\n"
        "    cap_drop:\n"
        "      - NET_RAW\n"
        "{% endif %}\n"
        "    networks: [front]\n"
    )
    assert check.load_compose(t)["services"]["thing"]["networks"] == ["front"]
