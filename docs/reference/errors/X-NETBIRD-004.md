# X-NETBIRD-004: NetBird management holds none of the identity service's signing keys

Generated from `ops/errors/catalog.yaml` by `ops/ci/check-error-catalog.py --write`; do not edit here. `X-NETBIRD-004` is an error of `netbird` that goat and goatbuilder carry and interpret. The same text offline: `goat explain X-NETBIRD-004` or `goatbuilder explain X-NETBIRD-004`.

## What it means

The sign-in at the identity service worked, and then every NetBird management call answers 401 `Token invalid`. management-a checks each token against the keys at the issuer's jwks URL, and it holds none that match. It logs one failed fetch when it starts (`could not get keys from location`), then `unable to find appropriate key` on each request: it tries the fetch again on each request, but NetBird logs why that fetch failed only at debug level. On a LAN goatnet, management-a fetches the keys through traefik, which serves the goatnet's own certificate. management-a trusts that certificate only through `SSL_CERT_FILE=/etc/netbird/lan-trust-bundle.pem`, which the LAN override `docker-compose.lan-tls.yml` sets (docs/design/internal-tls-ca.md §6.4).

## Why it happens

- management-a was created by a compose call that did not name docker-compose.lan-tls.yml, so it has no SSL_CERT_FILE
- the issuer's name (oauth2.&lt;site>.&lt;zone>) does not resolve inside the management-a container

## What to do

One line per step or alternative:

```text
ssh <host> "sudo docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' management-a | grep -c '^SSL_CERT_FILE='" (0: the trust is missing)
goatbuilder standup <name> --site <name> --from 10 --to 10 (lan-traefik-routes.yml recreates traefik and management-a with the LAN override when SSL_CERT_FILE is missing)
ssh <host> sudo docker exec management-a getent hosts oauth2.<site>.<zone> (no answer: the issuer's name does not resolve in the container)
```

## Read more

- [`docs/design/internal-tls-ca.md`](../../../docs/design/internal-tls-ca.md)
- [Every error code](../errors.md)
- [How errors are interpreted](../../design/error-interpretation.md)
