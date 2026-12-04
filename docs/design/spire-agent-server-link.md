# How the co-located SPIRE agent reaches its server

| Field | Value |
|---|---|
| Status | Built: the agent in the server's network namespace, dialling 127.0.0.1; the `spire` role bringing the agent up with the server once the server reports healthy, and refusing (`X-ANSIBLE-007`) when it never does; the `goat_container_netns_detached` gauge and the `ContainerNetnsDetached` alert where goat-obs runs on the mgmt host (`ops/ansible/obs.yml`). Not built: the gauge and alert on a site with a dedicated obs host. Measured: the DNS questions each address form asks, and what each kind of server restart does to the agent, on Docker Compose 5.2.0 (below). |
| Scope | The SPIRE agent that runs on the same host as the SPIRE server, from `ops/compose/mgmt-host/docker-compose.spire.yml`. An agent-only host (`spire_agent_only`) runs `docker-compose.spire-agent.yml` and dials the address its configuration names; this document does not change it. |
| Code | `ops/compose/mgmt-host/docker-compose.spire.yml`, `ops/ansible/roles/spire/templates/agent.conf.j2`, `ops/ansible/roles/spire/tasks/main.yml` (`up spire-server`, the health wait, `up spire-agent with the healthy spire-server`), `ops/errors/catalog.d/X-ANSIBLE-007.yaml`, `ops/ansible/roles/spire/tasks/server-conf-reload.yml`, `ops/compose/goat-obs/textfile-cron/goat-obs-textfile.sh`, `ops/compose/goat-obs/prometheus/rules/container-health.yml` |
| Tests | `tests/test_spire_agent_dials_server_by_address.py`, `tests/test_goat_obs_textfile_netns.py`, `ops/compose/goat-obs/prometheus/tests/container-netns.test.yml` |

## The rule

The co-located agent asks no DNS question to reach its server. It runs in the server's network namespace (`network_mode: "service:spire-server"`) and its `agent.conf` names the server as `127.0.0.1:8081`.

## Why an address and not the name

SPIRE's agent dials its server through gRPC's DNS resolver. Given a name, that resolver asks for the SRV record `_grpclb._tcp.<name>` on every dial, one more time for each search suffix in the container's `resolv.conf`, and then the address record. Docker's embedded DNS knows the container name `spire-server` but holds no SRV record for it, so it forwards that question to the host's upstream resolver. The name of an internal service then leaves the host on every redial.

Measured with spire-agent 1.11.2, 1.12.4, 1.13.3 and 1.14.0 against a stand-in server, capturing the agent's DNS inside its network namespace:

| `server_address` | DNS questions while redialling |
|---|---|
| `spire-server` | SRV `_grpclb._tcp.spire-server`, the same with each search suffix, then A `spire-server`; every version |
| `spire-server.` | SRV `_grpclb._tcp.spire-server` and A `spire-server`; no search-suffix copies |
| an IP address | none |

No release in that range changes this, so a version bump is not a fix. The server has no fixed address on the `mgmt` network: that network has no `ipam` block, on purpose (`docker-compose.yml`). Sharing the server's network namespace gives the agent an address that never changes: loopback.

## Restarts

The agent stays in the network namespace it joined at start, and its container names the server container it joined by id. Measured on Docker Compose 5.2.0 with stand-in containers:

| What happens to the server | The agent |
|---|---|
| `docker compose restart spire-server` | restarted by Compose with it, into the server's new namespace (`depends_on: spire-server: restart: true`) |
| `docker compose up -d spire-server` that recreates it (a changed image or environment) | not touched: stays in the removed container's namespace, with loopback only |
| `docker compose up -d spire-server spire-agent` that recreates it | stopped before the server starts, recreated once the server is healthy, in its namespace |
| `docker compose up -d spire-server spire-agent` while the server is not healthy | recreated and left created, not running, until the next `up` with a healthy server: no Workload API socket, and no `goat_container_netns_detached` series, since the publisher reads running containers only. The `up` fails (`dependency failed to start`), `ContainerUnhealthy` fires for the server, and `ComposeServiceNotRunning` fires for the agent where `mgmt-host-compose-watch` runs |
| Docker's restart policy (the server process exits) or `docker restart spire-server` | stays in the server's old namespace, with loopback only |

`docker restart spire-agent` puts the agent back after a server restart. After a server recreate it fails (`joining network namespace of container: No such container`) and leaves the agent stopped, with no Workload API socket. Every `docker compose up -d` that names the agent recreates it, even when nothing changed, and that is what puts it back in every case. Hosts install `docker-compose-plugin` unpinned (`roles/docker-engine/defaults/main.yml`), so these rows hold for the Compose a host runs only as far as it behaves as 5.2.0 does.

The `spire` role keeps the two together. It brings the server up alone (`up spire-server`), restarts it to load a changed `server.conf` (`server-conf-reload.yml`, `docker restart spire-server`), and then reads the health Docker records for the server (`docker inspect -f '{{.State.Health.Status}}' spire-server`) up to `spire_server_health_retries` + 1 times (16), `spire_server_health_delay_s` seconds apart (6): about 90 s, which covers the server's 20-second start period and two 30-second healthcheck intervals after it. A server that is not recorded healthy in that time is refused. Under `--check` the role neither waits nor refuses, since no command runs. It reads Docker's recorded status, not a fresh `spire-server healthcheck`, because the agent's `depends_on` (`condition: service_healthy`) gates on that status, and it lags a server that has recovered by up to one healthcheck interval (30 s): an `up` naming the agent in that gap fails and leaves the agent created, not running. Once Docker records the server as healthy and the agent container exists, it runs `up` naming both services, which brings the agent into the server's current namespace whether the server was recreated, restarted or left as it was. A server that never reports healthy is refused with `X-ANSIBLE-007`, and the agent is left as it was: still running and serving the SVIDs it holds, rather than replaced by one that never starts. Once the agent exists, each role run recreates it twice (with the healthy server, then in `up spire-agent`), and each time the Workload API socket that sidecars on the host mount (`/run/spire/sockets/agent.sock`) is absent until the agent is up again.

A detached agent keeps serving the SVIDs it holds until they expire and logs `Synchronize failed ... dial tcp 127.0.0.1:8081: connect: connection refused` on every sync. Its own healthcheck (`spire-agent healthcheck`) still passes: SPIRE's agent health check tests only the Workload API socket, not the server. The healthcheck stays, as a check of that socket.

The signal for a detached agent is the `ContainerNetnsDetached` alert (warning, after 10 minutes). The root cron `goat-obs-textfile.sh` publishes `goat_container_netns_detached{cid,name,peer}` every 5 minutes for each running container started in another container's network namespace: 1 when its `/proc/<pid>/ns/net` differs from its peer's or the peer container no longer exists (`peer` is then the removed container's short id), 0 when they match. A peer that exists but is stopped is left out; the stopped-service alerts cover it. The alert names the repair, to run only once `docker inspect -f '{{.State.Health.Status}}' spire-server` reports `healthy` (an `up` while it is not healthy replaces the detached agent, which still serves the SVIDs it holds, with one that does not run): re-run the `spire` role, or run the role's own command in `spire_compose_dir`, naming both services:

```
docker compose --env-file .env --env-file .env.spire -f docker-compose.yml -f docker-compose.spire.yml -f docker-compose.spire-bundle.yml up -d spire-server spire-agent
```

With the same environment and files as the role, Compose leaves the server as it is and recreates the agent. The cron and the alert rules are installed by `ops/ansible/obs.yml`, for a site whose goat-obs stack runs on the mgmt host.
