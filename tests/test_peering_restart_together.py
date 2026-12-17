"""Phase 12 restarts the edge router and the republisher together, in one task.

Phase 12 of a peering runs two plays: peering-zenoh-edge.yml on the edge host,
then peering-republisher.yml on our core. Each restarts its stack at the end of
its own play when its files changed, so a CA stage stopped the flow twice, the
edge first and the republisher about 15 s later. With
goat_peering_restart_together on, neither role restarts: each records the
restart it owes on its host, and the last play of peering-republisher.yml
restarts every owed stack in one task, on the edge and core hosts at once. A
host's mark is removed only after its restart succeeds, so a failed run leaves
the restart owed to the next one.

The roles' own handlers run here against a stand-in docker that records each
call; nothing leaves the machine.
"""
import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ANSIBLE = REPO / "ops" / "ansible"
needs_ansible = pytest.mark.skipif(shutil.which("ansible-playbook") is None, reason="ansible-playbook not installed")

FAKE_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in *"$FAKE_DOCKER_FAIL"*) [ -n "$FAKE_DOCKER_FAIL" ] && exit 1 ;; esac
case "$1" in inspect) echo 4242 ;; compose) sleep "${FAKE_DOCKER_SECONDS:-0}" ;; esac
exit 0
"""

# The restarted edge's own connections, as `nsenter -t <pid> -n ss -tan` reads them,
# and whether our core answers a TLS handshake on its port from the edge's namespace
# (`openssl s_client`: a published port whose router is still starting reads 0 bytes).
# FAKE_CORE_CLOSED_PROBES: the number of first handshakes our core does not answer, as
# while our core router is still starting after the restart.
FAKE_NSENTER = """#!/usr/bin/env bash
case "$*" in *s_client*)
  m=$(( $(cat "$FAKE_TLS_COUNT" 2>/dev/null || echo 0) + 1 ))
  echo "$m" > "$FAKE_TLS_COUNT"
  if [ "${FAKE_CORE_PORT:-open}" = open ] && [ "$m" -gt "${FAKE_CORE_CLOSED_PROBES:-0}" ]; then
    echo "SSL handshake has read 1868 bytes and written 409 bytes"
  else echo "SSL handshake has read 0 bytes and written 409 bytes"; fi
  exit 0 ;;
esac
printf '%s\\n' "$FAKE_SS"
"""
REACHED = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nESTAB 0 0 172.18.0.2:51000 192.0.2.10:7447"


def env_for(tmp):
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    (bindir / "nsenter").write_text(FAKE_NSENTER)
    (bindir / "nsenter").chmod(0o755)
    return dict(os.environ, FAKE_SS=REACHED, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(tmp / "ansible"),
                ANSIBLE_ROLES_PATH=str(tmp / "roles"), PATH=f"{bindir}:{os.environ['PATH']}",
                FAKE_DOCKER_LOG=str(tmp / "docker.log"), FAKE_DOCKER_FAIL="",
                FAKE_TLS_COUNT=str(tmp / "tls.count"))


def docker_calls(tmp, what="compose"):
    log = tmp / "docker.log"
    return [c for c in (log.read_text().splitlines() if log.exists() else []) if c.startswith(what)]


def handlers_play(tmp, together):
    """The two roles' handlers alone, notified as their tasks notify them."""
    for role, src in (("edge-handlers", "goat-zenoh-edge"), ("republisher-handlers", "goat-fed-republisher")):
        (tmp / "roles" / role).mkdir(parents=True, exist_ok=True)
        link = tmp / "roles" / role / "handlers"
        if not link.exists():
            link.symlink_to(ANSIBLE / "roles" / src / "handlers")
    certs = tmp / "certs"
    certs.mkdir(exist_ok=True)
    (certs / ".restart-pending").write_text("")
    play = [{
        "hosts": "localhost", "gather_facts": False,
        "vars": {"goat_zenoh_edge_stack": "goat-zenoh-edge-ally", "goat_zenoh_edge_cert_dir": str(certs),
                 "goat_fed_republisher_stack": "goat-fed-republisher-ally",
                 "goat_restart_owed_dir": str(tmp / "owed"), "goat_peering_restart_together": together},
        "roles": ["edge-handlers", "republisher-handlers"],
        "tasks": [{"name": "files changed", "ansible.builtin.debug": {"msg": "changed"}, "changed_when": True,
                   "notify": ["Restart goat zenoh edge", "Clear goat zenoh edge restart-pending",
                              "Restart goat fed republisher"]}],
    }]
    (tmp / "play.yml").write_text(json.dumps(play))
    # ops/ansible/ansible.cfg turns become on; the handlers here write only
    # under tmp, as the user running the test.
    argv = ["ansible-playbook", "-i", "localhost,", "-c", "local", "-e", f"ansible_python_interpreter={sys.executable}",
            "-e", "ansible_become=false", str(tmp / "play.yml")]
    return subprocess.run(argv, cwd=ANSIBLE, env=env_for(tmp), capture_output=True, text=True, timeout=300)


@needs_ansible
def test_together_the_roles_owe_their_restarts_and_restart_nothing(tmp_path):
    out = handlers_play(tmp_path, True)
    assert out.returncode == 0, out.stdout + out.stderr
    assert docker_calls(tmp_path) == [], "no stack restarts inside its own play"
    owed = tmp_path / "owed"
    edge = (owed / "goat-zenoh-edge-ally").read_text().splitlines()
    rep = (owed / "goat-fed-republisher-ally").read_text().splitlines()
    assert edge == ["/opt/goat-zenoh-edge-ally", str(tmp_path / "certs" / ".restart-pending")], edge
    assert rep == ["/opt/goat-fed-republisher-ally"], rep
    assert {f.stat().st_uid for f in owed.iterdir()} == {os.getuid()}, "written without privilege escalation"
    assert (tmp_path / "certs" / ".restart-pending").exists(), "pending stays until the edge has restarted"


@needs_ansible
def test_by_default_each_role_restarts_in_its_own_play(tmp_path):
    out = handlers_play(tmp_path, False)
    text = out.stdout + out.stderr
    assert "RUNNING HANDLER [edge-handlers : Restart goat zenoh edge]" in text, text
    assert not (tmp_path / "owed").exists(), "nothing is owed when the roles restart themselves"


def two_hosts(tmp):
    """An edge host and a core host, each with its own marks."""
    hosts = {}
    for name in ("edge-1", "core-1"):
        owed = tmp / name / "owed"
        owed.mkdir(parents=True)
        hosts[name] = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable,
                       "goat_restart_owed_dir": str(owed), "ansible_become": False}
    hosts["edge-1"].update({"goat_zenoh_edge_partner_id": "ally", "goat_zenoh_edge_core_endpoints": ["tls/192.0.2.10:7447"],
                            "goat_zenoh_edge_inward_settle_seconds": 0,
                            "goat_zenoh_edge_inward_wait_seconds": 4,
                            "goat_zenoh_edge_inward_poll_seconds": 1})
    pending = tmp / "edge-1" / ".restart-pending"
    pending.write_text("")
    (tmp / "edge-1" / "owed" / "goat-zenoh-edge-ally").write_text(f"/opt/goat-zenoh-edge-ally\n{pending}\n")
    (tmp / "core-1" / "owed" / "goat-fed-republisher-ally").write_text("/opt/goat-fed-republisher-ally\n")
    inv = {"all": {"children": {"peering_edges": {"hosts": {"edge-1": hosts["edge-1"]}},
                                "peering_cores": {"hosts": {"core-1": hosts["core-1"]}}}}}
    (tmp / "inventory.yml").write_text(json.dumps(inv))


def last_play(tmp, together, fail="", ss=None, **fake):
    env = env_for(tmp)
    env["FAKE_DOCKER_FAIL"] = fail
    if ss is not None:
        env["FAKE_SS"] = ss
    env.update({k.upper(): str(v) for k, v in fake.items()})
    argv = ["ansible-playbook", "-i", str(tmp / "inventory.yml"), "peering-republisher.yml",
            "--tags", "peering-restart-together", "--limit", "edge-1:core-1",
            "-e", f"goat_peering_restart_together={str(together).lower()}", "-e", "ansible_become=false"]
    return subprocess.run(argv, cwd=ANSIBLE, env=env, capture_output=True, text=True, timeout=300)


@needs_ansible
def test_the_last_play_restarts_the_edge_and_the_republisher_in_one_task(tmp_path):
    two_hosts(tmp_path)
    out = last_play(tmp_path, True)
    text = out.stdout
    assert out.returncode == 0, text + out.stderr
    calls = docker_calls(tmp_path)
    assert sorted(calls) == ["compose --project-directory /opt/goat-fed-republisher-ally restart",
                             "compose --project-directory /opt/goat-zenoh-edge-ally restart"], calls
    task = text.split("TASK [")[1:]
    restarting = [t for t in task if "restart every stack this run owes" in t.splitlines()[0]]
    assert len(restarting) == 1 and "changed: [edge-1]" in restarting[0] and "changed: [core-1]" in restarting[0], text
    assert [m for h in ("edge-1", "core-1") for m in (tmp_path / h / "owed").glob("goat-*")] == [], "marks cleared after the restart"
    assert not (tmp_path / "edge-1" / ".restart-pending").exists(), "the edge's pending file goes with its mark"
    assert docker_calls(tmp_path, "inspect") == ["inspect -f {{.State.Pid}} goat-zenoh-edge-ally"], \
        "the restarted edge's connections are read after the restart, on the edge alone"
    assert text.index("restart every stack this run owes") < text.index("refuse an edge that never reached the core"), text


@needs_ansible
def test_together_an_edge_that_does_not_reach_the_core_after_the_restart_is_refused(tmp_path):
    two_hosts(tmp_path)
    out = last_play(tmp_path, True, ss="State Recv-Q Send-Q Local Address:Port Peer Address:Port")
    text = out.stdout
    assert out.returncode != 0, text
    assert "goat-zenoh-edge refuses" in text and "NO connection" in text, text
    assert not (tmp_path / "core-1" / "owed" / "goat-fed-republisher-ally").exists(), "the core's restart still ran"


@needs_ansible
def test_together_the_check_waits_for_a_core_that_is_still_starting(tmp_path):
    # The same restart restarts our core router, which listens only once it has
    # loaded its storages; the edge reaches it a few reads later. The check waits
    # for that instead of refusing on its first read.
    two_hosts(tmp_path)
    out = last_play(tmp_path, True, fake_core_closed_probes=2)
    text = out.stdout
    assert out.returncode == 0, text + out.stderr
    assert int((tmp_path / "tls.count").read_text()) == 3, "tried again until our core answered"


@needs_ansible
def test_together_a_core_that_never_accepts_is_not_blamed_on_the_edge(tmp_path):
    # Our core does not answer on its port within the wait: the refusal says so and
    # does not send the reader to F-474 or the edge's trust configuration.
    two_hosts(tmp_path)
    out = last_play(tmp_path, True, ss="State Recv-Q Send-Q Local Address:Port Peer Address:Port",
                    fake_core_port="closed")
    text = out.stdout
    assert out.returncode != 0, text
    assert "our core router did not answer a TLS handshake at tls/192.0.2.10:7447" in text, text
    assert "F-474" not in text.split("refuse an edge whose core never answered")[1], text


@needs_ansible
def test_together_only_a_connection_the_edge_opened_counts(tmp_path):
    # A socket with the core's port as its LOCAL address is the core's side (or a
    # proxy in front of it), not the edge's link to the core.
    two_hosts(tmp_path)
    out = last_play(tmp_path, True, ss="State Recv-Q Send-Q Local Address:Port Peer Address:Port\n"
                    "ESTAB 0 0 192.0.2.10:7447 192.0.2.10:51000")
    text = out.stdout
    assert out.returncode != 0, text
    assert "our core answers on its port, but the edge container has NO connection" in text, text


@needs_ansible
def test_a_failed_restart_keeps_its_mark_for_the_next_run(tmp_path):
    two_hosts(tmp_path)
    out = last_play(tmp_path, True, fail="goat-zenoh-edge-ally")
    assert out.returncode != 0, out.stdout
    assert (tmp_path / "edge-1" / "owed" / "goat-zenoh-edge-ally").exists(), "the edge still owes its restart"
    assert (tmp_path / "edge-1" / ".restart-pending").exists()
    assert not (tmp_path / "core-1" / "owed" / "goat-fed-republisher-ally").exists(), "the core's restart succeeded"


def one_machine(tmp, **hostvars):
    """An edge and a core that are the same machine: one directory of marks, which is returned."""
    two_hosts(tmp)
    inv = json.loads((tmp / "inventory.yml").read_text())
    groups = inv["all"]["children"]
    shared = tmp / "edge-1" / "owed"
    groups["peering_cores"]["hosts"]["core-1"]["goat_restart_owed_dir"] = str(shared)
    groups["peering_edges"]["hosts"]["edge-1"].update(hostvars)
    groups["peering_cores"]["hosts"]["core-1"].update(hostvars)
    (tmp / "inventory.yml").write_text(json.dumps(inv))
    (shared / "goat-fed-republisher-ally").write_text("/opt/goat-fed-republisher-ally\n")
    return shared


@needs_ansible
def test_an_edge_and_a_core_on_one_machine_restart_each_stack_once(tmp_path):
    # The task runs for both hosts at once. The stand-in docker takes three seconds a
    # stack, so without the lock the second copy would restart the stack the first is
    # still restarting; with it the second waits, and the run says so.
    shared = one_machine(tmp_path)
    out = last_play(tmp_path, True, fake_docker_seconds=3)
    assert out.returncode == 0, out.stdout + out.stderr
    assert f"s for another restart on this host ({shared}/.lock)" in out.stdout, out.stdout
    assert sorted(docker_calls(tmp_path)) == ["compose --project-directory /opt/goat-fed-republisher-ally restart",
                                              "compose --project-directory /opt/goat-zenoh-edge-ally restart"]
    assert [f.name for f in shared.iterdir()] == [".lock"], "both marks cleared"


@needs_ansible
def test_a_restart_that_never_ends_fails_the_waiting_run_and_restarts_nothing(tmp_path):
    shared = one_machine(tmp_path, goat_restart_owed_wait_seconds=1)
    with open(shared / ".lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = last_play(tmp_path, True)
    text = out.stdout + out.stderr
    assert out.returncode != 0, text
    assert f"another restart on this host has held {shared}/.lock for 1 s; this task restarted nothing." in text, text
    assert f"fuser -v {shared}/.lock" in text and "journalctl -u docker" in text, text
    assert docker_calls(tmp_path) == [], "nothing was restarted"
    assert sorted(f.name for f in shared.glob("goat-*")) == ["goat-fed-republisher-ally", "goat-zenoh-edge-ally"], "both restarts stay owed"


@needs_ansible
def test_switched_off_the_last_play_touches_only_our_core(tmp_path):
    two_hosts(tmp_path)
    out = last_play(tmp_path, False)
    assert out.returncode == 0, out.stdout + out.stderr
    assert docker_calls(tmp_path) == ["compose --project-directory /opt/goat-fed-republisher-ally restart"]
    assert (tmp_path / "edge-1" / "owed" / "goat-zenoh-edge-ally").exists(), "the edge host is not this run's"
    assert docker_calls(tmp_path, "inspect") == [], "no reach check on an edge this run did not touch"
