"""Class 5 Ory writes run only at the hub (island-mode-write-inventory.md K8).

refuse_unless_hub(tool) runs ory-site-is-hub.sh, which reads this site's own
record in its kratos database: its Spock node against the hub goat_hub_site
names. It returns None when the write may run (this site is the hub, or the
database has no Spock node), else the exit code to stop with, 2; the reader
has then printed GB-562, GB-563 or GB-564. Copy the reader beside the script on a
host, as this module is.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
READERS = (
    os.path.join(HERE, "ory-site-is-hub.sh"),
    os.path.join(HERE, "..", "ansible", "roles", "ory", "files", "ory-site-is-hub.sh"),
)


def refuse_unless_hub(tool):
    for reader in READERS:
        if os.path.isfile(reader):
            return subprocess.run(["bash", reader, tool], check=False).returncode or None
    print(f"GB-564: {tool} refused: ory-site-is-hub.sh is not beside this script; "
          "copy it from ops/ansible/roles/ory/files/", file=sys.stderr)
    return 2
