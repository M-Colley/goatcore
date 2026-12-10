"""check-hydra-client-writers.py refuses a Hydra OAuth2 client write that no
include of roles/ory/tasks/hub-only.yml precedes, and accepts one it does."""
import importlib.util
import tempfile
import textwrap
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "check_hydra_client_writers", Path(__file__).with_name("check-hydra-client-writers.py"))
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

WRITE = """
- name: create the client
  ansible.builtin.uri:
    url: "{{ hydra }}/admin/clients"
    method: POST
"""
READ = """
- name: read the client
  ansible.builtin.uri:
    url: "{{ hydra }}/admin/clients/x"
"""
GATE_ROLE = """
- name: only at the hub
  ansible.builtin.include_tasks: "{{ role_path }}/../ory/tasks/hub-only.yml"
  vars: {ory_hub_only_tool: x}
"""


def scan(files):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for rel, text in files.items():
            p = root / "ops" / "ansible" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(text))
        return check.scan(root)


def test_an_ungated_role_write_is_refused():
    bad = scan({"roles/x/tasks/main.yml": READ + WRITE})
    assert len(bad) == 1 and "create the client" in bad[0]


def test_a_gate_before_the_write_passes():
    assert scan({"roles/x/tasks/main.yml": GATE_ROLE + READ + WRITE}) == []


def test_a_gate_after_the_write_is_refused():
    assert len(scan({"roles/x/tasks/main.yml": WRITE + GATE_ROLE})) == 1


def test_a_write_inside_a_block_after_the_gate_passes():
    block = "- name: b\n  block:\n" + textwrap.indent(WRITE, "    ")
    assert scan({"roles/x/tasks/main.yml": GATE_ROLE + block}) == []


def test_a_play_gated_in_pre_tasks_passes_and_ungated_is_refused():
    gate = "    - name: g\n      ansible.builtin.include_tasks: roles/ory/tasks/hub-only.yml\n"
    write = textwrap.indent(WRITE, "    ")
    gated = f"- hosts: all\n  pre_tasks:\n{gate}  tasks:\n{write}"
    ungated = f"- hosts: all\n  tasks:\n{write}"
    assert scan({"p.yml": gated}) == []
    assert len(scan({"p.yml": ungated})) == 1


def test_reads_alone_pass():
    assert scan({"roles/x/tasks/main.yml": READ}) == []


def test_a_play_file_with_an_fqcn_import_playbook_is_read_as_plays():
    write = textwrap.indent(WRITE, "    ")
    for key in ("import_playbook", "ansible.builtin.import_playbook", "ansible.legacy.import_playbook"):
        text = f"- {key}: other.yml\n- hosts: all\n  tasks:\n{write}"
        assert len(scan({"p.yml": text})) == 1, key


def test_a_file_that_does_not_parse_fails_the_check():
    bad = scan({"roles/x/tasks/main.yml": "- name: [unclosed\n"})
    assert len(bad) == 1 and "does not parse" in bad[0]
