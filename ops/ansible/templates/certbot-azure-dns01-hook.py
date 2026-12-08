#!/usr/bin/env python3
"""certbot manual hook: answer a DNS-01 challenge in Azure DNS.

Installed on relays as /usr/local/sbin/goat-certbot-azure-dns01 by
ops/ansible/tasks/relay-dns01-azure.yml, and used as

  certbot certonly --manual --preferred-challenges dns \
    --manual-auth-hook    '/usr/local/sbin/goat-certbot-azure-dns01 auth' \
    --manual-cleanup-hook '/usr/local/sbin/goat-certbot-azure-dns01 cleanup'

certbot records both hooks in the renewal conf, so the systemd timer renews
unattended with the same code.

Auth is an Entra ID service principal (client credentials), with DNS Zone
Contributor on the one zone. `check` proves the zone is reachable before
certbot runs.

Config: a JSON file (default /etc/letsencrypt/azure-dns01.json, 0600) with
  tenant_id, client_id, client_secret, subscription_id, resource_group,
  zone_name, environment ("public" | "usgovernment" | "china"),
  ttl, propagation_seconds.

Python standard library only, so it adds no package to the relay.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CONFIG_PATH = os.environ.get("GOAT_AZURE_DNS01_CONFIG", "/etc/letsencrypt/azure-dns01.json")
DNS_API = "2018-05-01"
CHALLENGE_LABEL = "_acme-challenge"
REQUIRED = ("tenant_id", "client_id", "client_secret", "subscription_id", "resource_group", "zone_name")

# Entra ID sign-in endpoint and Azure Resource Manager endpoint per cloud.
CLOUDS = {
    "public": ("https://login.microsoftonline.com", "https://management.azure.com"),
    "usgovernment": ("https://login.microsoftonline.us", "https://management.usgovcloudapi.net"),
    "china": ("https://login.chinacloudapi.cn", "https://management.chinacloudapi.cn"),
}


class HookError(Exception):
    pass


def relative_name(domain, zone):
    """Record-set name of the challenge for `domain`, relative to `zone`."""
    domain = domain.rstrip(".").lower()
    zone = zone.rstrip(".").lower()
    if domain == zone:
        return CHALLENGE_LABEL
    if not domain.endswith("." + zone):
        raise HookError("domain %s is not in zone %s" % (domain, zone))
    return "%s.%s" % (CHALLENGE_LABEL, domain[: -(len(zone) + 1)])


def add_value(records, value):
    """TXT records with `value` added once, keeping any other values."""
    out = [r for r in records if r.get("value")]
    if not any(value in r["value"] for r in out):
        out.append({"value": [value]})
    return out


def remove_value(records, value):
    """TXT records with every record carrying `value` removed."""
    return [r for r in records if r.get("value") and value not in r["value"]]


def load_config(path):
    with open(path) as fh:
        cfg = json.load(fh)
    missing = [k for k in REQUIRED if not str(cfg.get(k, "")).strip()]
    if missing:
        raise HookError("%s: empty: %s" % (path, ", ".join(missing)))
    cfg["environment"] = cfg.get("environment") or "public"
    if cfg["environment"] not in CLOUDS:
        raise HookError("%s: environment must be one of %s" % (path, ", ".join(sorted(CLOUDS))))
    return cfg


def _post_form(url, form):
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def token(cfg):
    """An ARM access token for the service principal (client credentials)."""
    login, arm = CLOUDS[cfg["environment"]]
    url = "%s/%s/oauth2/v2.0/token" % (login, urllib.parse.quote(cfg["tenant_id"]))
    form = {
        "grant_type": "client_credentials",
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "scope": arm + "/.default",
    }
    try:
        return _post_form(url, form)["access_token"]
    except urllib.error.HTTPError as err:
        raise HookError(
            "sign-in for client %s in tenant %s: HTTP %s (client secret wrong or expired?)"
            % (cfg["client_id"], cfg["tenant_id"], err.code)
        )
    except urllib.error.URLError as err:
        raise HookError("sign-in endpoint %s unreachable: %s" % (login, err.reason))


def _arm(method, url, bearer, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Authorization": "Bearer " + bearer, "Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as err:
        return err.code, {}


def _zone_url(cfg):
    return "%s/subscriptions/%s/resourceGroups/%s/providers/Microsoft.Network/dnsZones/%s" % (
        CLOUDS[cfg["environment"]][1],
        urllib.parse.quote(cfg["subscription_id"]),
        urllib.parse.quote(cfg["resource_group"]),
        urllib.parse.quote(cfg["zone_name"]),
    )


def _txt_url(cfg, name):
    return "%s/TXT/%s?api-version=%s" % (_zone_url(cfg), urllib.parse.quote(name), DNS_API)


def _update(cfg, bearer, name, change):
    """Read-modify-write one TXT record set, guarded by its ETag."""
    url = _txt_url(cfg, name)
    for _ in range(5):
        status, current = _arm("GET", url, bearer)
        if status == 404:
            records, cond = [], {"If-None-Match": "*"}
        elif status == 200:
            records = current.get("properties", {}).get("TXTRecords", [])
            cond = {"If-Match": current.get("etag", "*")}
        else:
            raise HookError("GET %s: HTTP %s" % (name, status))
        new = change(records)
        if new == records and status == 404:
            return
        if new:
            body = {"properties": {"TTL": int(cfg.get("ttl", 60)), "TXTRecords": new}}
            status, _ = _arm("PUT", url, bearer, body, cond)
        else:
            status, _ = _arm("DELETE", url, bearer, None, cond)
        if status in (200, 201, 202, 204) or (not new and status == 404):
            return
        if status != 412:
            raise HookError("write %s: HTTP %s (DNS Zone Contributor granted?)" % (name, status))
    raise HookError("write %s: record kept changing underneath (HTTP 412 five times)" % name)


def cmd_check(cfg):
    status, _ = _arm("GET", "%s?api-version=%s" % (_zone_url(cfg), DNS_API), token(cfg))
    if status != 200:
        raise HookError(
            "zone %s in %s: HTTP %s. The service principal needs DNS Zone Contributor on the zone."
            % (cfg["zone_name"], cfg["resource_group"], status)
        )
    print("ok: client %s can read zone %s" % (cfg["client_id"], cfg["zone_name"]))


def cmd_auth(cfg):
    domain, value = os.environ["CERTBOT_DOMAIN"], os.environ["CERTBOT_VALIDATION"]
    name = relative_name(domain, cfg["zone_name"])
    _update(cfg, token(cfg), name, lambda r: add_value(r, value))
    time.sleep(int(cfg.get("propagation_seconds", 30)))


def cmd_cleanup(cfg):
    domain, value = os.environ["CERTBOT_DOMAIN"], os.environ["CERTBOT_VALIDATION"]
    name = relative_name(domain, cfg["zone_name"])
    _update(cfg, token(cfg), name, lambda r: remove_value(r, value))


def main(argv):
    commands = {"check": cmd_check, "auth": cmd_auth, "cleanup": cmd_cleanup}
    if len(argv) != 2 or argv[1] not in commands:
        sys.stderr.write("usage: %s check|auth|cleanup\n" % argv[0])
        return 64
    try:
        commands[argv[1]](load_config(CONFIG_PATH))
    except (HookError, KeyError, OSError, ValueError) as err:
        sys.stderr.write("goat-certbot-azure-dns01: %s\n" % err)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
