# breakglass-node

The host-side facts a `BREAKGLASS` node ([ADR 1114](../../../../docs/adr/1114-breakglass-node-class-and-two-path-reach.md)) needs that no other role owns. Playbook: `ops/ansible/breakglass-nodes.yml`. Every part is opt-in from the site's group_vars; `defaults/main.yml` says why each exists.

1. The bad-day transport's package, and tailscale's netfilter mode asserted so the two transports coexist.
2. A time source and a boot-time clock step for sites where NTP cannot work.
3. A DNS-over-TLS resolver for sites that block port 53 egress.
4. The out-of-band interface's route metric (ADR 1114 §5).
5. The site machines' SSH host keys, by LAN address, for SSH from the node over the site LAN (ADR 1326).
6. The platform-admin roster (`admin_authorized_keys`, from `PLATFORM_ADMIN_SSH_PUBKEYS`) in the login account's authorized_keys; an empty roster fails the converge (`tasks/admin-keys.yml`, ADR 1181). The node class runs no host baseline, so this is where a break-glass node gets every platform admin's key.

## The out-of-band route metric (ADR 1114 §5)

| Part | Status |
|---|---|
| `breakglass_oob_interface` names the out-of-band interface; `breakglass_oob_route_metric` (default 1000) sets its metric, under NetworkManager or systemd-networkd, whichever owns the interface | **built**, not measured on a real node |
| After applying, every default route via that interface sits strictly above every other default route, or the converge fails, naming each route's interface and metric | **built**, not measured on a real node |

Tested by `tests/test_breakglass_oob_route_metric.py`, against stand-in `nmcli`, `networkctl` and `ip`. The tasks touch only the named interface; the test checks that no command names the primary.

## SSH to the site's machines over the LAN (ADR 1326)

On a bad day an administrator reaches the node over its own transport and continues by SSH over the site LAN (ADR 1326 decisions 2 and 5). The administrator's key is checked by the machine; this part has the node check the machine's key.

| Part | Status |
|---|---|
| `breakglass_lan_ssh_targets` lists the site's machines (`host`, `addr`, optional `name`). For each, the run reads the machine's SSH host public keys and its IPv4 addresses on the machine, and refuses, naming the entry, when `addr` is not one of them or no key is found | **built**, measured by `tests/test_breakglass_lan_ssh_known_hosts.py` |
| `/etc/ssh/goat-site-lan-known-hosts` holds those keys under each LAN address and name; `/etc/ssh/ssh_config.d/50-goat-site-lan.conf` sends `ssh <name>` and `ssh <addr>` to the LAN address, checks the key against that file only (`StrictHostKeyChecking yes`, no user known_hosts, `UpdateHostKeys no`), and the run checks each name with `ssh -G` | **built**, measured: against a real sshd, the declared key connects through to authentication and any other key is refused before it |
| An empty list removes both files | **built** |
