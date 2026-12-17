# goat-registry

The goatnet's own image registry on a site's site-cache host. Decision:
[ADR 1350](../../../../docs/adr/1350-a-goatnet-pulls-its-pinned-images-from-its-own-registry-filled-by-digest-and-reached-over-mutual-tls.md).
Design: [goat-image-registry.md](../../../../docs/design/goat-image-registry.md).

Two containers of one pinned registry image share one storage directory:

| Listener | Binds to | Who uses it | Auth | Storage |
|---|---|---|---|---|
| `registry-read` | `goat_registry_read_bind:goat_registry_read_port` | every host of the site, to pull | a client certificate from the internal CA | read-only |
| `registry-write` | `127.0.0.1:goat_registry_write_port` | goatbuilder's fill, over its SSH connection | the fill password | read-write |

Both run with the container service profile: no capabilities, `no-new-privileges`,
read-only root with an in-memory `/tmp`, a process limit and a memory limit.

## Variables

| Variable | Default | Meaning |
|---|---|---|
| `goat_registry_enabled` | `false` | the role does nothing unless true |
| `goat_registry_read_bind` | `""` | the site address hosts pull from; required; every-interface addresses are refused |
| `goat_registry_tls_cert_src`, `_tls_key_src` | `""` | server certificate and key on the controller (`cert-sign`, `serverAuth`, SAN the name hosts use) |
| `goat_registry_client_ca_src` | `""` | the internal CA certificate that verifies host client certificates |
| `goat_registry_fill_htpasswd` | `""` | one bcrypt htpasswd line for the fill; set from the controller's environment, never committed |
| `goat_registry_read_port`, `_write_port` | `5443`, `5444` | listener ports |

Hosts that pull get the CA and their client certificate from the `docker-engine` role:
`docker_engine_image_registry: "<host>:<port>"` and its three `*_src` files.

## Run

```bash
ansible-playbook -i <inventory> ops/ansible/goat-registry.yml -e target=<site-cache group>
```

## Test

`tests/test_goat_registry.py`.
