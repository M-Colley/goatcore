# DNS-01 providers for the management host's public certificate

| Field | Value |
|---|---|
| Status | **Built** (Cloudflare, the default; Azure DNS, opt-in): rendered and pre-flight tested offline at the CI tier. Azure DNS issuance and renewal against a real zone are built; they count as measured once a goatnet runs them (ADR 1307 decision 4). |
| Decision | [ADR 1307](../adr/1307-any-cloud-provider-may-serve-any-service-adopted-one-at-a-time-after-goatbuilder-1-0.md) (Accepted; decision 5 amended 2026-12-08): any provider may answer the DNS-01 challenge, opt-in, and Cloudflare stays the default, the public DNS tier of [ADR 0312](../adr/0312-dns-two-tier.md), which ADR 1307 amends. Azure DNS for this challenge is the first adoption ADR 1307 names. It changes only which provider answers the challenge, so under decision 6 it needs no further ADR. |
| Related | `ops/ansible/traefik-acme.yml`, `ops/ansible/templates/traefik-acme/docker-compose.acme.yml.j2`, `ops/ansible/mgmt-host.yml` (the `.env` writer), [pluggable-dependencies.md](pluggable-dependencies.md) row 15 |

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

## Checks

- **Pre-flight (built).** `traefik-acme.yml` refuses an unknown provider, an Azure site whose tenant id, client id, client secret, subscription id or resource group is empty (it prints the names, never a value), and a `public_mgmt_fqdn` outside a pinned `traefik_acme_azure_zone_name`.
- **The `.env` writer (built).** `mgmt-host.yml` is the one full writer of `/opt/mgmt-host/.env`; on a host with the ACME overlay it renders the provider's credential key and refuses to write a `.env` without it, so a routine converge cannot drop the resolver.
- **Stand-up (built).** Phase 7 of `goat-standup.sh` and `goatbuilder standup` passes no credential on the command line for an Azure site; it first tests that `AZURE_DNS_CLIENT_SECRET_<SITE>` is set, so `standup-phase-run` names a missing secret before the play starts. `posture.py` treats `AZURE` names as outside values, never generated.
- **Stale challenge clean-up.** `cf-acme-challenge-clean.py` speaks the Cloudflare API only; on an Azure site the served-certificate repair skips it and goes straight to the Traefik restart and re-check.
