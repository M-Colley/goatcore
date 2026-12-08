---
heading: For someone deploying
title: "Fixed: a LAN joiner whose site places the identity console on another node no longer stops at its front door with GB-641"
---

At a LAN site with the identity console on and lan-coredns deployed in the
same `join-node` run, a core node that does not carry the console ran a
strict front door (`lan-traefik-routes.yml`) before lan-coredns was up, and
stopped with GB-641. The front door now leaves the console's DNS check to a
later strict run whenever this run deploys lan-coredns after it. Where the
run plans no console's Traefik run, a step right after lan-coredns runs the
play's DNS tasks alone (`--tags console-dns`, with
`-e lan_routes_check_console_dns=true`), so no run ends without the check.
The play's guard looks for `ansible-inventory` beside the Python running it,
then on `PATH` (a pip `--user` install), and stops with GB-643 when neither
has it.
