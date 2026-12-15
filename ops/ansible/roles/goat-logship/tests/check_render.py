#!/usr/bin/env python3
"""Checks a goat-logship render (tests/render.yml) for GHSA-x44g.

check_render.py <dir> <case>; case is one of
  default      every container-stdout source on, mesh-bound
  no-docker    all three container-stdout sources off
  bind-all     logship_bind_all: true
  goat-edr     logship_source_goat_edr: true
Prints one line per check; exits 1 on any failure.
"""
import sys

import yaml

d, case = sys.argv[1], sys.argv[2]
fails = 0


def check(ok, what):
    global fails
    print(("  ok   " if ok else "  FAIL ") + what)
    fails += 0 if ok else 1


with open(f"{d}/docker-compose.yml") as compose_file:
    compose = yaml.safe_load(compose_file)
with open(f"{d}/vector.yaml") as vector_file:
    vector = yaml.safe_load(vector_file)
svc = compose["services"]
vec = svc["goat-logship"]

# 1. Vector never holds the Docker socket, in any case.
vols = [v.split(":")[0] for v in vec.get("volumes", [])]
check(not any("docker.sock" in v for v in vec.get("volumes", [])),
      "Vector mounts no Docker socket")
check(not any(v.startswith("/var/lib/docker") for v in vols),
      "Vector mounts nothing under /var/lib/docker")

# 1b. Each log source mounts its log's directory, never the log file: a bind
#     whose source does not exist yet makes Docker create a directory there.
log_srcs = [v.split(":")[0] for v in vec.get("volumes", []) if v.startswith("/var/log/")]
check("/var/log/audit" in log_srcs, "auditd: /var/log/audit is mounted (directory)")
check(not any(v.endswith(".log") or v.endswith(".json") or v.endswith(".jsonl") for v in log_srcs),
      f"no log file is a bind source, only directories ({log_srcs})")

# 2. Vector runs as a non-root user, without capabilities.
user = str(vec.get("user", ""))
uid, _, gid = user.partition(":")
check(uid.isdigit() and int(uid) != 0 and gid.isdigit() and int(gid) != 0,
      f"Vector runs as a non-root uid:gid ({user!r})")
check("0" not in [str(g) for g in vec.get("group_add", [])],
      f"no root group added ({vec.get('group_add')})")
check(vec.get("cap_drop") == ["ALL"], "Vector drops every capability")
check("no-new-privileges:true" in vec.get("security_opt", []),
      "Vector has no-new-privileges")

# 3. The metrics port.
ports = [str(p) for p in vec.get("ports", [])]
if case == "bind-all":
    check(ports == ["9598:9598"], f"bind_all publishes on every interface ({ports})")
else:
    check(ports == ["127.0.0.1:9598:9598", "100.64.0.7:9598:9598", "172.17.0.1:9598:9598"],
          f"metrics port bound to loopback, mesh and bridge gateway only ({ports})")
    check(all(p.count(":") == 2 for p in ports), "no port is published without a host address")

# 4. The Docker API proxy.
proxy = svc.get("goat-logship-docker-proxy")
docker_srcs = {k: v for k, v in vector["sources"].items() if v.get("type") == "docker_logs"}
if case == "no-docker":
    check(proxy is None, "no Docker API proxy when no source reads container stdout")
    check(not docker_srcs, "no docker_logs source rendered")
    check("goat-logship-docker" not in compose.get("networks", {}), "no proxy network")
    check(all("docker.sock" not in str(s.get("volumes", [])) for s in svc.values()),
          "no service mounts the Docker socket")
else:
    sockdir = "/opt/goat-logship/docker-proxy-socket"
    check(proxy is not None, "Docker API proxy service rendered")
    check("/var/run/docker.sock:/var/run/docker.sock" in proxy.get("volumes", []),
          "only the proxy mounts the Docker socket")
    check(str(proxy.get("user")) == "996:997",
          f"proxy runs as its own uid with the collector's gid ({proxy.get('user')})")
    check([str(g) for g in proxy.get("group_add", [])] == ["983"], "proxy gets the socket's group")
    check(proxy.get("read_only") is True and proxy.get("cap_drop") == ["ALL"],
          "proxy: read-only root, no capabilities")
    check(proxy.get("network_mode") == "none" and "networks" not in proxy and "ports" not in proxy,
          "proxy has no network and publishes no port")
    check("goat-logship-docker" not in compose.get("networks", {}), "no proxy TCP network")
    check(f"{sockdir}:/run/goat-logship-docker-proxy" in proxy.get("volumes", []),
          "proxy writes its socket into the socket dir")
    check(f"{sockdir}:/run/goat-logship-docker-proxy:ro" in vec.get("volumes", []),
          "Vector mounts the socket dir read-only")
    ep = "\n".join(proxy.get("entrypoint", []))
    # $$ is compose's escape for a literal $.
    check('chmod 0660 "$$s"' in ep and "nginx -c /etc/goat-logship-docker-proxy/nginx.conf" in ep,
          "proxy entrypoint starts nginx and makes its socket 0660")
    check(sorted(docker_srcs) == ["admit_audit", "oauth2_proxy", "traefik"],
          f"docker_logs sources ({sorted(docker_srcs)})")
    check(all(s.get("docker_host") == "unix:///run/goat-logship-docker-proxy/api.sock" for s in docker_srcs.values()),
          "every docker_logs source goes through the proxy's unix socket")
    with open(f"{d}/docker-proxy.nginx.conf") as proxy_file:
        conf = proxy_file.read()
    listens = [l.strip() for l in conf.splitlines() if l.strip().startswith("listen")]
    check(listens == ["listen unix:/run/goat-logship-docker-proxy/api.sock;"],
          f"proxy listens on the unix socket only, no TCP ({listens})")
    check("limit_except GET" in conf and "server unix:/var/run/docker.sock;" in conf,
          "proxy config: GET/HEAD only, upstream is the Docker socket")

# 5. The exporter address inside the container and the guard.
check(vector["sinks"]["metrics"]["address"] == "0.0.0.0:9598",
      "exporter listens in its own netns; host exposure is the ports list")
if case not in ("bind-all", "no-counter", "no-ct"):
    with open(f"{d}/logship-expose-guard.nft") as guard_file:
        nft = guard_file.read()
    check("ip daddr 100.64.0.7 tcp dport 9598 counter drop" in nft
          and "ct original ip daddr 100.64.0.7 ct original proto-dst 9598 counter drop" in nft,
          "exposure guard drops non-mesh traffic to the mesh-bound port")
    check('iifname != "lo" iifname != "br-0123456789ab" ip daddr 172.17.0.1 tcp dport 9598 counter drop' in nft
          and 'iifname != "br-0123456789ab" meta l4proto tcp ct original ip daddr 172.17.0.1 ct original proto-dst 9598 counter drop' in nft,
          "exposure guard admits the gateway binding only from the scraper's bridge")

# 6. The sinks to the obs hosts' log receivers (ADR 1331). Case obs-sink sets
#    two receivers; every other case sets none.
helper = svc.get("goat-logship-spiffe-helper")
if case == "obs-sink":
    check(vec.get("command") == ["--config", "/etc/vector/vector.yaml", "--config", "/etc/vector/obs-sink.yaml"],
          f"Vector loads vector.yaml and the sink file ({vec.get('command')})")
    check("/opt/goat-logship/obs-sink.yaml:/etc/vector/obs-sink.yaml:ro" in vec.get("volumes", []),
          "the sink file is mounted read-only where Vector loads it")
    check("/opt/goat-logship/svid:/svid:ro" in vec.get("volumes", []),
          "Vector mounts the SVID directory read-only")
    check(sorted(vec.get("extra_hosts", [])) == ["obs-log-receiver.obs-a:192.0.2.20",
                                                 "obs-log-receiver.obs-b:192.0.2.21"],
          f"each receiver's DNS name resolves to its LAN address ({vec.get('extra_hosts')})")
    check("goat-logship-spiffe-helper" in vec.get("depends_on", [])
          and "goat-logship-docker-proxy" in vec.get("depends_on", []),
          f"Vector starts after the helper and the proxy ({vec.get('depends_on')})")
    check(helper is not None, "spiffe-helper service rendered")
    check(helper is not None and str(helper.get("user")) == str(vec.get("user")),
          "the helper runs as the collector's uid:gid, so its 0600 key is Vector's alone")
    check(helper is not None and helper.get("network_mode") == "none" and "ports" not in helper
          and helper.get("cap_drop") == ["ALL"],
          "the helper has no network, no port and no capabilities")
    check(helper is not None and str(helper.get("image", "")).endswith("@sha256:" + "1" * 64),
          "the helper image is the digest-pinned one")
    check(helper is not None and "/run/spire/sockets:/run/spire/sockets:ro" in helper.get("volumes", [])
          and "/opt/goat-logship/svid:/svid" in helper.get("volumes", []),
          "the helper reads the agent socket and writes the SVID directory")
    check(vec.get("entrypoint") == ["/bin/sh", "/etc/vector/vector-svid-restart.sh"]
          and "/opt/goat-logship/vector-svid-restart.sh:/etc/vector/vector-svid-restart.sh:ro" in vec.get("volumes", [])
          and vec.get("environment", {}).get("SVID_DIR") == "/svid"
          and vec.get("restart") == "unless-stopped",
          "Vector runs under vector-svid-restart.sh, which restarts it on a new SVID")
    with open(f"{d}/obs-sink.yaml") as sink_file:
        sinks = yaml.safe_load(sink_file)["sinks"]
    check(sorted(sinks) == ["obs_lan_1", "obs_lan_2"], f"one sink per receiver ({sorted(sinks)})")
    check(not (set(sinks) & set(vector.get("sinks", {}))), "the sink file adds names vector.yaml does not use")
    inputs = set(vector.get("sources", {})) | set(vector.get("transforms", {}))
    check(all(set(s["inputs"]) <= inputs for s in sinks.values()),
          "every sink input is a component of vector.yaml")
    check(sinks["obs_lan_2"]["address"] == "obs-log-receiver.obs-b:6001", "the receiver's port is used")
    # Vector 0.44 refuses a disk buffer under two 128 MiB data files plus its
    # 32-byte ledger and exits on start.
    check(all(s["buffer"]["type"] == "disk" and int(s["buffer"]["max_size"]) >= 268435488
              and s["buffer"]["when_full"] == "block" for s in sinks.values()),
          f"each sink's disk buffer is at or above Vector's 268435488-byte floor "
          f"({sorted(s['buffer']['max_size'] for s in sinks.values())})")
    tls = sinks["obs_lan_1"]["tls"]
    check(tls.get("verify_certificate") is True and tls.get("verify_hostname") is True
          and tls.get("crt_file") == "/svid/logship.crt" and tls.get("key_file") == "/svid/logship.key"
          and tls.get("ca_file") == "/svid/bundle.crt",
          "mutual TLS with the helper's files, the receiver's certificate and name verified")
    with open(f"{d}/spiffe-helper.conf") as helper_conf:
        conf = helper_conf.read()
    check('svid_file_name        = "logship.crt"' in conf and 'svid_key_file_name    = "logship.key"' in conf
          and 'svid_bundle_file_name = "bundle.crt"' in conf and 'cert_dir              = "/svid"' in conf,
          "the helper writes the file names the sinks read")
else:
    check(vec.get("command") == ["--config", "/etc/vector/vector.yaml"], "no receivers: Vector loads vector.yaml alone")
    check(helper is None and "extra_hosts" not in vec, "no receivers: no spiffe-helper and no extra hosts")
    check(not any(":/svid" in v for v in vec.get("volumes", [])), "no receivers: no SVID mount")
    check("entrypoint" not in vec and "SVID_DIR" not in vec.get("environment", {}),
          "no receivers: Vector's own entrypoint")

# goat-edr's events (edr:goat).
edr_path = "/var/log/goat-edr/events.jsonl"
if case == "goat-edr":
    src = vector["sources"].get("goat_edr", {})
    check(src.get("type") == "file" and src.get("include") == [edr_path],
          "goat-edr: a file source reads goat-edr's events")
    tr = vector["transforms"].get("goat_edr_ocsf", {})
    check(tr.get("inputs") == ["goat_edr"] and '"dictionary_id": "edr:goat"' in tr.get("source", ""),
          "goat-edr: the transform tags dictionary_id edr:goat")
    sinks_in = [s.get("inputs", []) for s in vector.get("sinks", {}).values()]
    check(any("goat_edr_ocsf" in i for i in sinks_in), "goat-edr: a sink reads the transform")
    check("/var/log/goat-edr:/var/log/goat-edr:ro" in vec.get("volumes", []),
          "goat-edr: its directory is mounted read-only")
else:
    check("goat_edr" not in vector["sources"] and "goat_edr_ocsf" not in vector["transforms"],
          "goat-edr source off by default")

if case == "no-counter":
    with open(f"{d}/logship-expose-guard.nft") as guard_file:
        nft = guard_file.read()
    check("counter" not in nft.split("table inet goat_logship_expose {", 1)[1]
          and "ip daddr 100.64.0.7 tcp dport 9598 drop" in nft,
          "a kernel without nft counters gets the same drops, uncounted")

if case == "no-ct":
    with open(f"{d}/logship-expose-guard.nft") as guard_file:
        nft = guard_file.read()
    body = nft.split("table inet goat_logship_expose {", 1)[1]
    check("ct " not in body,
          "a kernel without nft conntrack gets no ct expression")
    check("hook prerouting priority dstnat - 10" in body
          and 'chain prerouting {' in body
          and body.split("chain prerouting {",1)[1].split("}",1)[0].count('iifname != "lo" iifname != "wt0" ip daddr 100.64.0.7 tcp dport 9598 counter drop') == 1,
          "without conntrack the DNAT path is dropped in prerouting, before the rewrite")
    check(body.split("chain prerouting {",1)[1].split("}",1)[0].count('iifname != "lo" iifname != "br-0123456789ab" ip daddr 172.17.0.1 tcp dport 9598 counter drop') == 1,
          "without conntrack the gateway binding is still admitted only from the scraper's bridge (and the host itself)")
    check('iifname != "lo" iifname != "wt0" ip daddr 100.64.0.7 tcp dport 9598 counter drop' in body,
          "the input path is unchanged without conntrack")

sys.exit(1 if fails else 0)
