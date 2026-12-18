# tang-server role tests

Parse-only smoke. Block 65C peer-auto-unlock behavior is exercised by
the cold-boot drill harness at
[`ops/scripts/cold-boot-drill.sh`](../../../../scripts/cold-boot-drill.sh)
against a real Orin pair on the canonical LAN.

Run: `./syntax-check.sh`.

`test_lan_class_needs_private_address.py` runs the listen-address pre-flight
on localhost for each address class: class `lan` accepts a private address
only (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10), and a public
address, 0.0.0.0 or a host name fails in every class.
Run: `python3 test_lan_class_needs_private_address.py`.
