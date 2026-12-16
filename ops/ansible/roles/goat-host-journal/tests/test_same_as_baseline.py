#!/usr/bin/env python3
"""goat-host-journal and mgmt-host-baseline.yml write the same file,
/etc/systemd/journald.conf.d/10-persistent.conf. They must write the same
bytes, for the defaults and for a goatnet's journald_* values, so a host that
runs both keeps one file and journald is not restarted by each in turn.

    python3 ops/ansible/roles/goat-host-journal/tests/test_same_as_baseline.py
"""
import pathlib
import sys

import jinja2
import yaml

ROLE = pathlib.Path(__file__).resolve().parent.parent
ANSIBLE = ROLE.parent.parent
DEST = "/etc/systemd/journald.conf.d/10-persistent.conf"


def env():
    return jinja2.Environment(keep_trailing_newline=True, undefined=jinja2.StrictUndefined)


def baseline_task():
    plays = yaml.safe_load((ANSIBLE / "mgmt-host-baseline.yml").read_text())
    found = [t for p in plays for t in p.get("tasks", []) or []
             if (t.get("ansible.builtin.copy") or {}).get("dest") == DEST]
    if len(found) != 1:
        sys.exit(f"FAIL: mgmt-host-baseline.yml has {len(found)} copy tasks to {DEST}, expected 1")
    return found[0]["ansible.builtin.copy"]["content"]


def render_role(goatnet):
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
    if defaults["goat_host_journal_dropin"] != DEST:
        sys.exit(f"FAIL: goat_host_journal_dropin is {defaults['goat_host_journal_dropin']}, mgmt-host-baseline.yml writes {DEST}")
    values = {k: env().from_string(v).render(**goatnet) for k, v in defaults.items() if isinstance(v, str)}
    return env().from_string((ROLE / "templates" / "10-persistent.conf.j2").read_text()).render(**values)


def render_baseline(goatnet):
    return env().from_string(baseline_task()).render(**goatnet)


def main():
    cases = [
        {},
        {"journald_system_max_use": "512M", "journald_system_keep_free": "256M", "journald_max_retention": "7day"},
    ]
    bad = 0
    for goatnet in cases:
        a, b = render_role(goatnet), render_baseline(goatnet)
        if a != b:
            bad += 1
            print(f"FAIL {goatnet or 'defaults'}:\n--- goat-host-journal\n{a}--- mgmt-host-baseline.yml\n{b}")
        else:
            print(f"ok {goatnet or 'defaults'}: same bytes")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
