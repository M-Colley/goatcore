"""The access-rule cutover's cut-off mode (F-591).

A site cut off from the others may only update the access rules it already has:
`ops/ansible/netbird-acl-cutover.yml -e cut_off=true` PUTs existing policy ids
and never creates or deletes one. NetBird assigns a created policy's id, so two
cut-off sites that each create the same rule leave two policies after the heal,
and a delete at one site is undone or doubled by the other (island-mode write
inventory, N15; partition harness `netbird-c5-policy-regenerate-no-duplicates`).
Where the run would create or delete a policy, it refuses with GB-295 before it
writes anything, naming each policy it would have created and each id it would
have deleted; the hub makes those changes after the heal.

The play runs on localhost against a stand-in NetBird management API that
records every request; nothing leaves the machine.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PLAY = REPO / "ops" / "ansible" / "netbird-acl-cutover.yml"
BOOTSTRAP = REPO / "ops" / "ansible" / "netbird-acl-bootstrap.yml"
# The standard invocation (standup phase 12, goatlite.md §11): groups, then the cutover, in one run.
CHAIN = (BOOTSTRAP, PLAY)
needs_ansible = pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook not installed")

TAG = "[L4-cutover via netbird-acl-cutover.yml]"
GROUPS = [{"id": "g-admin", "name": "ZAGROS-ADMIN"}, {"id": "g-infra", "name": "ZAGROS-INFRA"}, {"id": "g-all", "name": "All"}]

TAXONOMY = {
    "netbird_acl_taxonomy": {"zagros": {"site_prefix": "ZAGROS", "groups": [{"suffix": "ADMIN"}, {"suffix": "INFRA"}]}},
    "netbird_exercises": {},
}


def matrix(action="disable"):
    return {
        "netbird_acl_matrix": {
            "zagros": {
                "cutover": {"default_policy_name_pattern": "^Default$", "default_policy_action": action},
                "rules": [
                    {"name": "admin to infra", "description": "operators reach the substrate", "sources": ["ADMIN"],
                     "destinations": ["INFRA"], "protocol": "all", "action": "accept", "bidirectional": True},
                    {"name": "infra to admin", "description": "the substrate answers", "sources": ["INFRA"],
                     "destinations": ["ADMIN"], "protocol": "all", "action": "accept", "bidirectional": True},
                ],
            }
        }
    }


def group(gid):
    """A group as NetBird's GET returns it inside a rule: its id and its name."""
    return next(g for g in GROUPS if g["id"] == gid)


def rule(src, dst, name="r"):
    return {"name": name, "enabled": True, "action": "accept", "protocol": "all", "bidirectional": True,
            "sources": [group(src)], "destinations": [group(dst)], "ports": []}


def policy(pid, name, src, dst, tagged=True):
    return {"id": pid, "name": name, "enabled": True,
            "description": f"generated {TAG}" if tagged else "hand-made",
            "rules": [rule(src, dst, name)]}


DEFAULT = {"id": "p-default", "name": "Default", "enabled": True, "description": "",
           "rules": [{"name": "Default", "enabled": True, "action": "accept", "protocol": "all", "bidirectional": True,
                      "sources": [{"id": "g-all", "name": "All"}], "destinations": [{"id": "g-all", "name": "All"}]}]}


class NetBird:
    """A stand-in management API: GET groups, peers and policies; every write recorded."""

    def __init__(self, policies):
        self.policies = policies
        self.writes = []
        api = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=None):
                data = json.dumps(body if body is not None else {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"/api/groups": GROUPS, "/api/peers": [], "/api/policies": api.policies}.get(self.path, []))

            def _write(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                api.writes.append((method, self.path, body))
                # As NetBird answers: the object written, with the id it assigned.
                self._send(200, dict(body, id="g-new" if self.path == "/api/groups" else "p-new"))

            def do_POST(self):
                self._write("POST")

            def do_PUT(self):
                self._write("PUT")

            def do_DELETE(self):
                self._write("DELETE")

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


# A stand-in for `docker exec <container> psql ...` on the site's primary: it
# answers the two reads spock-cut-off.sh makes from FAKE_SPOCK ("none" = no
# Spock; "fail" = psql fails; "subfail" = Spock is there but its subscriptions
# cannot be read; otherwise "<name>=<status>,..."), and records each SQL it was
# given, so a test can show the read wrote nothing.
FAKE_DOCKER = """#!/usr/bin/env bash
sql="${@: -1}"
printf '%s\n' "$sql" >> "$FAKE_DOCKER_LOG"
case "$FAKE_SPOCK" in fail) echo "psql: connection refused" >&2; exit 2;; esac
case "$FAKE_SPOCK:$sql" in subfail:*sub_show_status*) echo "ERROR: permission denied for function sub_show_status" >&2; exit 1;; esac
case "$sql" in
  *to_regnamespace*) [ "$FAKE_SPOCK" = none ] && echo f || echo t ;;
  *sub_show_status*) IFS=, ; for kv in $FAKE_SPOCK; do printf '%s|%s\n' "${kv%%=*}" "${kv#*=}"; done ;;
  *) echo "unexpected SQL: $sql" >&2; exit 9 ;;
esac
"""


def site(tmp, hub=None, spock="none", site_id="zagros", intra=False, mesh=False):
    """An inventory where localhost is the primary of the site group zagros_hosts,
    laid out as a real goatnet's: site_id (its Spock node is site_id with '-' as
    '_', plus '_a' with intra_site_pair), goatnet_hub_site naming the hub's
    Spock node (None: undeclared), a netbird_mgmt replication set when `mesh`,
    and a docker on PATH that reports `spock` for the site's NetBird database."""
    host = {"router_role": "A", "site_id": site_id, "intra_site_pair": intra}
    if hub:
        host["goatnet_hub_site"] = hub
    if mesh:
        host["spock_mesh_databases"] = [{"name": "netbird", "replication_sets": ["netbird_mgmt"]}]
    inv = {"all": {"hosts": {"localhost": {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}},
                   "children": {"zagros_hosts": {"hosts": {"localhost": host}}}}}
    (tmp / "inventory.yml").write_text(json.dumps(inv))
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    return {"inventory": tmp / "inventory.yml", "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_SPOCK": spock,
            "FAKE_DOCKER_LOG": str(tmp / "docker.log")}


def run(tmp, nb, *extra, action="disable", plays=(PLAY,), taxonomy=None, at=None):
    (tmp / "taxonomy.yml").write_text(json.dumps(taxonomy or TAXONOMY))
    (tmp / "matrix.yml").write_text(json.dumps(matrix(action)))
    env = dict(os.environ, ZAGROS_NB_API_TOKEN="t", ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(tmp / "ansible"))
    inventory = "localhost,"
    if at:
        inventory = str(at["inventory"])
        env.update({k: v for k, v in at.items() if k != "inventory"})
    argv = ["ansible-playbook", "-i", inventory, *[str(p) for p in plays], "-e", "target_site=zagros",
            "-e", f"taxonomy_path={tmp / 'taxonomy.yml'}", "-e", f"matrix_path={tmp / 'matrix.yml'}",
            "-e", f"netbird_mgmt_url={nb.url}", "-e", "netbird_api_ca=public"]
    for e in extra:
        argv += ["-e", e]
    return subprocess.run(argv, cwd=REPO / "ops" / "ansible", env=env, capture_output=True, text=True, timeout=300)


@pytest.fixture
def drifted_and_missing():
    # "admin to infra" exists with a drifted destination; "infra to admin" is missing.
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-admin")])
    yield nb
    nb.close()


@needs_ansible
def test_cut_off_refuses_a_create_naming_it_and_writes_nothing(tmp_path, drifted_and_missing):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", "cut_off=true")
    text = out.stdout + out.stderr
    assert out.returncode != 0, text
    assert "GB-295" in text, text
    assert "infra to admin" in text, "names the policy it would have created"
    assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"


@needs_ansible
def test_cut_off_updates_existing_ids_only(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-admin"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=apply", "cut_off=true")
        assert out.returncode == 0, out.stdout + out.stderr
        assert [(m, p) for m, p, _ in nb.writes] == [("PUT", "/api/policies/p-1")], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_cut_off_refuses_a_reap_naming_the_id(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin"),
                  policy("p-old", "retired rule", "g-admin", "g-infra")])
    try:
        out = run(tmp_path, nb, "mode=apply", "cut_off=true", "reap_orphans=true")
        text = out.stdout + out.stderr
        assert out.returncode != 0 and "GB-295" in text, text
        assert "p-old" in text, "names the id it would have deleted"
        assert nb.writes == [], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_cut_off_refuses_deleting_the_default_policy(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=enforce", "confirm_cutover=YES", "cut_off=true", action="delete")
        text = out.stdout + out.stderr
        assert out.returncode != 0 and "GB-295" in text, text
        assert "p-default" in text, text
        assert nb.writes == [], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_cut_off_still_disables_the_default_policy(tmp_path):
    # Disabling the Default policy is a PUT of an existing id: allowed while cut off.
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=enforce", "confirm_cutover=YES", "cut_off=true")
        assert out.returncode == 0, out.stdout + out.stderr
        assert [(m, p) for m, p, _ in nb.writes] == [("PUT", "/api/policies/p-default")], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_without_cut_off_the_cutover_creates_as_before(tmp_path, drifted_and_missing):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply")
    assert out.returncode == 0, out.stdout + out.stderr
    assert sorted((m, p) for m, p, _ in nb.writes) == [("POST", "/api/policies"), ("PUT", "/api/policies/p-1")], nb.writes


# The chained form standup runs: netbird-acl-bootstrap.yml creates missing groups
# before the cutover. A created group gets an id NetBird assigns, as a policy does,
# so two cut-off sites that each create it leave two groups of one name after the
# heal. With cut_off=true the bootstrap refuses a create with GB-295 too, before
# any write.
WITH_OBS = {"netbird_acl_taxonomy": {"zagros": {"site_prefix": "ZAGROS", "groups": [
    {"suffix": "ADMIN"}, {"suffix": "INFRA"}, {"suffix": "OBS"}]}}, "netbird_exercises": {}}


@needs_ansible
def test_chained_cut_off_refuses_a_missing_group_and_writes_nothing(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=apply", "cut_off=true", plays=CHAIN, taxonomy=WITH_OBS)
        text = out.stdout + out.stderr
        assert out.returncode != 0, text
        assert "GB-295" in text, text
        assert "ZAGROS-OBS" in text, "names the group it would have created"
        assert nb.writes == [], f"a refusal writes nothing, no group and no policy: {nb.writes}"
    finally:
        nb.close()


@needs_ansible
def test_chained_cut_off_with_every_group_present_updates_existing_ids_only(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-admin"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=apply", "cut_off=true", plays=CHAIN)
        assert out.returncode == 0, out.stdout + out.stderr
        assert [(m, p) for m, p, _ in nb.writes] == [("PUT", "/api/policies/p-1")], nb.writes
    finally:
        nb.close()


@needs_ansible
def test_chained_without_cut_off_the_bootstrap_creates_a_missing_group_as_before(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=apply", plays=CHAIN, taxonomy=WITH_OBS)
        assert out.returncode == 0, out.stdout + out.stderr
        assert ("POST", "/api/groups") in [(m, p) for m, p, _ in nb.writes], nb.writes
    finally:
        nb.close()


# Class 5 without the flag (design island-mode-multi-writer.md §3; inventory
# N15): on a goatnet that declares a hub, only the hub creates or deletes a
# policy, and only while its Spock subscriptions for the NetBird database all
# replicate. The play decides both by itself, before any write.
@needs_ansible
def test_a_site_that_is_not_the_hub_refuses_a_create_without_the_flag(tmp_path, drifted_and_missing):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub="elburz_a", spock="sub_zagros_a_elburz_a=replicating", intra=True))
    text = out.stdout + out.stderr
    assert out.returncode != 0 and "GB-295" in text, text
    assert "zagros_a is not the goatnet's hub (elburz_a)" in text, text
    assert "infra to admin" in text, "names the policy it would have created"
    assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"


@needs_ansible
def test_a_site_that_is_not_the_hub_still_updates_existing_ids(tmp_path):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-admin"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub="elburz_a", spock="sub_zagros_a_elburz_a=replicating", intra=True))
        assert out.returncode == 0, out.stdout + out.stderr
        assert [(m, p) for m, p, _ in nb.writes] == [("PUT", "/api/policies/p-1")], nb.writes
    finally:
        nb.close()


@needs_ansible
@pytest.mark.parametrize("spock,shown", [("sub_zagros_elburz=disabled", "sub_zagros_elburz disabled"),
                                         ("sub_zagros_elburz=replicating,sub_zagros_tabriz=down", "sub_zagros_tabriz down"),
                                         ("fail", "cannot read")])
def test_the_hub_cut_off_refuses_a_create_without_the_flag(tmp_path, drifted_and_missing, spock, shown):
    nb = drifted_and_missing
    at = site(tmp_path, hub="zagros_a", spock=spock, intra=True)
    out = run(tmp_path, nb, "mode=apply", at=at)
    text = out.stdout + out.stderr
    assert out.returncode != 0 and "GB-295" in text, text
    assert shown in text, text
    assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"
    reads = Path(at["FAKE_DOCKER_LOG"]).read_text()
    assert all(w not in reads.upper() for w in ("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE")), reads


@needs_ansible
def test_the_hub_replicating_creates(tmp_path, drifted_and_missing):
    # goatnet_hub_site names the hub's Spock node: site_id plus _a with an intra-site pair.
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub="zagros_a", spock="sub_zagros_a_elburz_a=replicating", intra=True))
    assert out.returncode == 0, out.stdout + out.stderr
    assert sorted((m, p) for m, p, _ in nb.writes) == [("POST", "/api/policies"), ("PUT", "/api/policies/p-1")], nb.writes


@needs_ansible
def test_one_site_with_no_hub_declared_creates_as_before(tmp_path, drifted_and_missing):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub=None, spock="fail"))
    assert out.returncode == 0, out.stdout + out.stderr
    assert ("POST", "/api/policies") in [(m, p) for m, p, _ in nb.writes], nb.writes


# The bootstrap creates groups (inventory N16) under the same class 5 rule: only
# the hub, and only while it replicates; no flag needed.
@needs_ansible
@pytest.mark.parametrize("hub,spock,shown", [("elburz_a", "sub_zagros_a_elburz_a=replicating", "zagros_a is not the goatnet's hub (elburz_a)"),
                                             ("zagros_a", "sub_zagros_a_elburz_a=disabled", "sub_zagros_a_elburz_a disabled"),
                                             ("zagros_a", "fail", "cannot read")])
def test_the_bootstrap_creates_no_group_away_from_the_hub_or_while_the_hub_is_cut_off(tmp_path, hub, spock, shown):
    nb = NetBird([DEFAULT, policy("p-1", "admin to infra", "g-admin", "g-infra"),
                  policy("p-2", "infra to admin", "g-infra", "g-admin")])
    try:
        at = site(tmp_path, hub=hub, spock=spock, intra=True)
        out = run(tmp_path, nb, "mode=apply", plays=(BOOTSTRAP,), taxonomy=WITH_OBS, at=at)
        text = out.stdout + out.stderr
        assert out.returncode != 0 and "GB-295" in text, text
        assert shown in text and "ZAGROS-OBS" in text, text
        assert nb.writes == [], f"a refusal writes nothing: {nb.writes}"
    finally:
        nb.close()


@needs_ansible
def test_the_bootstrap_at_the_hub_replicating_creates_the_group(tmp_path):
    nb = NetBird([DEFAULT])
    try:
        out = run(tmp_path, nb, "mode=apply", plays=(BOOTSTRAP,), taxonomy=WITH_OBS,
                  at=site(tmp_path, hub="zagros_a", spock="sub_zagros_a_elburz_a=replicating", intra=True))
        assert out.returncode == 0, out.stdout + out.stderr
        assert ("POST", "/api/groups") in [(m, p) for m, p, _ in nb.writes], nb.writes
    finally:
        nb.close()


@needs_ansible
@pytest.mark.parametrize("hub,intra,site_id,creates", [
    ("zagros", True, "zagros", False),           # the site name is not its node: zagros_a is not the hub zagros
    ("zagros_a", False, "zagros", False),        # without the pair the node is zagros
    ("zagros_west", False, "zagros-west", True),  # a hyphenated site_id: its node has '_'
    ("zagros-west", False, "zagros-west", False),
])
def test_the_hub_is_compared_by_its_spock_node_name(tmp_path, drifted_and_missing, hub, intra, site_id, creates):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub=hub, spock="sub_x=replicating", site_id=site_id, intra=intra))
    text = out.stdout + out.stderr
    if creates:
        assert out.returncode == 0, text
        assert ("POST", "/api/policies") in [(m, p) for m, p, _ in nb.writes], nb.writes
    else:
        assert out.returncode != 0 and "GB-295" in text and "is not the goatnet's hub (" + hub + ")" in text, text
        assert nb.writes == [], nb.writes


@needs_ansible
@pytest.mark.parametrize("spock,mesh,shown", [
    ("none", True, "it declares a netbird_mgmt replication set"),
    ("sub_zagros_elburz=replicating", False, "replicating: 1 subscription(s)"),
    ("sub_zagros_elburz=disabled", False, "cut off: sub_zagros_elburz disabled"),
    # Spock on the NetBird database, its subscriptions unreadable: it may be one of several sites.
    ("subfail", False, "Spock is present, its subscriptions are not"),
])
def test_several_sites_with_no_hub_declared_refuse(tmp_path, drifted_and_missing, spock, mesh, shown):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub=None, spock=spock, mesh=mesh))
    text = out.stdout + out.stderr
    assert out.returncode != 0 and "GB-295" in text, text
    assert "the goatnet declares no hub (goatnet_hub_site)" in text and shown in text, text
    assert nb.writes == [], nb.writes


@needs_ansible
def test_the_hub_with_its_subscriptions_unreadable_refuses(tmp_path, drifted_and_missing):
    nb = drifted_and_missing
    out = run(tmp_path, nb, "mode=apply", at=site(tmp_path, hub="zagros_a", spock="subfail", intra=True))
    text = out.stdout + out.stderr
    assert out.returncode != 0 and "GB-295" in text and "Spock is present, its subscriptions are not" in text, text
    assert nb.writes == [], nb.writes


CUT_OFF = REPO / "ops" / "postgres" / "spock" / "cut-off" / "spock-cut-off.sh"


@pytest.mark.parametrize("spock,rc,line", [
    ("none", 0, "one site: no Spock"),
    ("", 0, "one site: no subscription"),
    ("sub_zagros_elburz=replicating", 0, "replicating: 1 subscription(s)"),
    ("sub_zagros_elburz=down", 3, "cut off: sub_zagros_elburz down"),
    ("fail", 2, "cannot read: postgres-a/netbird: psql: connection refused"),
    # Spock answered, its subscriptions did not: a caller counts this as several sites.
    ("subfail", 4, "cannot read: postgres-a/netbird: Spock is present, its subscriptions are not: "
                   "ERROR: permission denied for function sub_show_status"),
])
def test_spock_cut_off_exit_codes(tmp_path, spock, rc, line):
    at = site(tmp_path, spock=spock)
    env = dict(os.environ, PATH=at["PATH"], FAKE_SPOCK=spock, FAKE_DOCKER_LOG=at["FAKE_DOCKER_LOG"])
    out = subprocess.run(["bash", str(CUT_OFF), "postgres-a", "netbird"], env=env, capture_output=True, text=True, timeout=30)
    assert (out.returncode, out.stdout.strip()) == (rc, line), out.stdout + out.stderr
