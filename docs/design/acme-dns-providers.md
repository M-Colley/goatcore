# DNS-01 providers for the public certificates of the management host and the relays

| Field | Value |
|---|---|
| Status | **Built** (Cloudflare, the default; Azure DNS, opt-in): rendered and pre-flight tested offline at the CI tier, for the management host and for the relays. Azure DNS issuance and renewal against a real zone are built; they count as measured once a goatnet runs them (ADR 1307 decision 4). |
| Decision | [ADR 1307](../adr/1307-any-cloud-provider-may-serve-any-service-adopted-one-at-a-time-after-goatbuilder-1-0.md) (Accepted; decision 5 amended 2026-12-08): any provider may answer the DNS-01 challenge, opt-in, and Cloudflare stays the default, the public DNS tier of [ADR 0312](../adr/0312-dns-two-tier.md), which ADR 1307 amends. Azure DNS for this challenge is the first adoption ADR 1307 names. It changes only which provider answers the challenge, so under decision 6 it needs no further ADR. |
| Related | `ops/ansible/traefik-acme.yml`, `ops/ansible/templates/traefik-acme/docker-compose.acme.yml.j2`, `ops/ansible/mgmt-host.yml` (the `.env` writer), `ops/ansible/goat-relay-deploy.yml` and `ops/ansible/relay-server.yml` with `ops/ansible/tasks/relay-dns01-azure.yml` (the relays), [pluggable-dependencies.md](pluggable-dependencies.md) row 15 |

## What it does

`traefik-acme.yml` gives a management host's Traefik a Let's Encrypt certificate by the DNS-01 challenge. The target group's `traefik_acme_dns_provider` picks who answers the challenge:

| Value | Provider | Credential | Where the secret lives |
|---|---|---|---|
| unset or `cloudflare` | Cloudflare DNS (lego `cloudflare`) | the goatnet's Cloudflare API token (`cloudflare_api_token`, a lookup of `CLOUDFLARE_API_TOKEN_<SITE>`) | `CLOUDFLARE_DNS_API_TOKEN` in `/opt/mgmt-host/.env` (0600) |
| `azure` | Azure DNS (lego `azuredns`) | an Entra ID service principal: tenant, client id and client secret, plus the subscription and resource group holding the zone | `TRAEFIK_ACME_AZURE_CLIENT_SECRET` in `/opt/mgmt-host/.env` (0600); the ids are rendered into the overlay, they are not secrets |

Unset, the play, the overlay and the `.env` render the Cloudflare path as before the switch (`tests/test_traefik_acme_dns_provider.py`, `tests/test_mgmt_host_acme_provider.py`).

## External services the Azure path adds

| Service | Used for | Set up by |
|---|---|---|
| Azure DNS | holds the zone; lego writes and removes the `_acme-challenge` TXT record | the zone owner |
| Entra ID service principal (app registration with a client secret) | authenticates lego to Azure DNS. `AZURE_AUTH_METHOD=env` pins that one credential, so lego never falls back to a managed-identity endpoint; the host needs no managed identity and may be on premises | the zone owner, once per zone |
| Azure RBAC role assignment | DNS Zone Contributor for the service principal, scoped to the one zone, not the resource group or subscription | the zone owner, once per zone |

Azure Key Vault and managed identity are not used.

## Relays

A relay serves its own Let's Encrypt certificate, issued by certbot on the relay: `goat-relay-deploy.yml` for goat-relay (`goat_relay_le_dns01`) and `relay-server.yml` for the NetBird relay (`relay_cert_dns01`). The relay group's `relay_dns01_provider` picks who answers that DNS-01 challenge:

| Value | Provider | Credential | Where the secret lives |
|---|---|---|---|
| unset or `cloudflare` | Cloudflare DNS (certbot's `dns-cloudflare` plugin) | the goatnet's Cloudflare API token (`cloudflare_api_token`) | `/etc/letsencrypt/cloudflare.ini` on the relay (0600) |
| `azure` | Azure DNS (certbot's manual mode with `templates/certbot-azure-dns01-hook.py`, installed as `/usr/local/sbin/goat-certbot-azure-dns01`) | an Entra ID service principal, as the management host's: `relay_dns01_azure_tenant_id`, `_client_id` and `_client_secret`, plus `_subscription_id`, `_resource_group` and `_zone_name`; `_environment` is `public` (default), `usgovernment` or `china` | `/etc/letsencrypt/azure-dns01.json` on the relay (0600); the relay group declares the secret as a lookup of `AZURE_DNS_CLIENT_SECRET_<SITE>`, so it is never on a command line |

certbot has no first-party Azure DNS plugin and Ubuntu packages none, so the hook does the DNS work with the Python standard library: it signs in with client credentials, writes the `_acme-challenge` TXT value into the zone guarded by the record set's ETag (so two relays renewing at once keep each other's value), and removes only its own value afterwards. certbot records the hooks in the renewal configuration, so the systemd timer renews through the same code, and each play's `certbot renew --dry-run` proves renewal for this path as for Cloudflare's. The service principal may be the management host's, when the relay names sit in the same zone. The relay runs on any cloud or on premises: it needs no managed identity.

Switching a relay from Cloudflare to Azure: the certificate Cloudflare issued has a renewal configuration that names the `dns-cloudflare` plugin. When that configuration does not name the Azure hook, `tasks/relay-dns01-azure.yml` issues the certificate again, once, with `--force-renewal`, which rewrites the configuration onto the hook; the play's renewal dry-run then proves the Azure path. Switching back to Cloudflare: the Cloudflare tasks issue only where no certificate exists, so `certbot delete --cert-name <relay_dns_name>` on the relay comes first.

Unset, both plays run every Cloudflare task as before and no Azure task (`tests/test_relay_dns01_provider.py`).

## Checks

- **Pre-flight (built).** `traefik-acme.yml` refuses an unknown provider, an Azure site whose tenant id, client id, client secret, subscription id or resource group is empty (it prints the names, never a value), and a `public_mgmt_fqdn` outside a pinned `traefik_acme_azure_zone_name`.
- **The `.env` writer (built).** `mgmt-host.yml` is the one full writer of `/opt/mgmt-host/.env`; on a host with the ACME overlay it renders the provider's credential key and refuses to write a `.env` without it, so a routine converge cannot drop the resolver.
- **Stand-up (built).** Phase 7 of `goat-standup.sh` and `goatbuilder standup` passes no credential on the command line for an Azure site; it first tests that `AZURE_DNS_CLIENT_SECRET_<SITE>` is set, so `standup-phase-run` names a missing secret before the play starts. `posture.py` treats `AZURE` names as outside values, never generated.
- **Relay pre-flight (built).** Both relay plays refuse an unknown `relay_dns01_provider`. `tasks/relay-dns01-azure.yml` refuses a relay whose tenant id, client id, client secret, subscription id, resource group or zone is empty (it prints the names, never a value), a `relay_dns_name` outside the zone, and an unknown cloud; on the relay, `goat-certbot-azure-dns01 check` signs in and reads the zone before certbot runs, and names the missing DNS Zone Contributor grant when it cannot (`tests/test_azure_dns01_hook.py`).
- **Stale challenge clean-up.** `cf-acme-challenge-clean.py` speaks the Cloudflare API only; on an Azure site the served-certificate repair skips it and goes straight to the Traefik restart and re-check.
