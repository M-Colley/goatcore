# traefik role tests

Parse-only smoke. End-to-end TLS-termination behavior is covered by the
mgmt-host bringup runbook
and the per-site `site-bootstrap.yml` Phase 2.5 step that mints + delivers
the offline-CA leaf cert and verifies HTTPS reachability.

Run: `./syntax-check.sh`.

## Key-exchange probe (ADR 1305)

`./pq-groups-probe.sh [traefik-image]` starts the pinned Traefik image (default:
`traefik_image` in `../defaults/main.yml`) with a browser-facing option set and
a mutual-TLS option set, and handshakes with a Go 1.26 client built with
`GOFIPS140=v1.0.0-c2097c7c` (client source: `pq-groups-probe/main.go`). It
asserts SecP256r1MLKEM768 for a client in FIPS mode that offers it first,
X25519MLKEM768 for a browser-like offer, and P-256 still accepted. Needs docker.
`.github/workflows/traefik-pq-groups.yml` runs it on every pinned Traefik image.
