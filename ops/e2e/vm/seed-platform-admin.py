#!/usr/bin/env python3
"""LAB ONLY. One synthetic platform administrator on a lab goatnet's founder,
with a password and an enrolled TOTP second factor, so a drill can sign in on
the web path at aal2 (gate rows I4 and I5).

    seed-platform-admin.py seed   --checkout DIR --goatnet NET --email NAME@example.org --out FILE
    seed-platform-admin.py remove --checkout DIR --goatnet NET --email NAME@example.org [--out FILE]

What confines it to a lab goatnet, checked before any write (GB-556):
- the goatnet's checkout (DIR, the one its founder was built from) holds
  ops/ansible/group_vars/NET_hosts/zz-vm-founder.yml with the line
  `goat_lab_harness: vm-founder` and `goat_lab_harness_zone: ZONE`, which only
  the VM harness writes (ops/e2e/vm/founder.sh); nothing that renders a real
  goatnet writes those keys (checked before any request);
- --kratos-admin and --kratos-public are loopback URLs (127.0.0.1, ::1 or
  localhost): run it on the founder box, which publishes Kratos's admin (4434)
  and public (4433) APIs on loopback, or through an SSH forward to them;
- the Kratos it reaches is that goatnet's own: the public base URL in a login
  flow's action is https://auth.NET.ZONE/, ZONE being `goat_lab_harness_zone`
  from the same file. This one read comes before any write.

seed creates the identity with a random password and no group, signs it in
at the public port to prove both ports are one Kratos (GB-556 and the identity
removed otherwise), then gives it its login group, PLATFORM-ADMIN, in
metadata_public (as the founder's first administrators are made,
ops/ansible/roles/ory/tasks/bootstrap-admin.yml), and enrols TOTP through the
API settings flow: Kratos's admin import takes no TOTP credential. It writes
the email, identity id, password and TOTP secret to FILE as JSON, created new
with mode 0600, and prints neither secret. The identity carries
metadata_admin.seeded_by = seed-platform-admin. seed refuses an identity that
already exists and a FILE that exists, and removes a half-made identity when
enrolment fails, naming it, and whether it holds PLATFORM-ADMIN, when that
removal fails. remove deletes only an identity this tool seeded, then FILE
when given, and only when FILE parses as this tool's secrets file for that
address; any other FILE refuses the remove before anything is deleted. It is
quiet when there is no identity. The address must be @example.org, so the
identity is plainly synthetic."""
import argparse
import base64
import http.client
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GROUP = "PLATFORM-ADMIN"
TAG = {"seeded_by": "seed-platform-admin"}
MARKER = "goat_lab_harness: vm-founder"
ZONE_KEY = "goat_lab_harness_zone"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class Refused(Exception):
    pass


# Loopback only, so no proxy from the environment is ever used.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(method, url, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/json"})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Session-Token", token)
    try:
        with OPENER.open(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else None
        except ValueError:
            return e.code, None


def lab_only(a):
    """GB-556 unless the goatnet carries the lab harness's marker and its zone, and both Kratos URLs are loopback.
    Makes no request."""
    vars_file = Path(a.checkout) / "ops/ansible/group_vars" / f"{a.goatnet}_hosts" / "zz-vm-founder.yml"
    try:
        lines = [l.strip() for l in vars_file.read_text().splitlines()]
    except OSError:
        lines = []
    zone = next((l.split(":", 1)[1].strip() for l in lines if l.startswith(ZONE_KEY + ":")), "")
    if MARKER not in lines or not zone:
        raise Refused(f"GB-556: {vars_file} does not hold `{MARKER}` and `{ZONE_KEY}`: only a goatnet the VM harness "
                      "built (ops/e2e/vm/founder.sh) carries them, and this tool runs on no other. Nothing was requested")
    for flag, url in (("--kratos-admin", a.kratos_admin), ("--kratos-public", a.kratos_public)):
        host = urllib.parse.urlparse(url).hostname
        if host not in LOOPBACK:
            raise Refused(f"GB-556: {flag} {url} is not a loopback URL: run on the founder box, or through an "
                          "SSH forward to its loopback Kratos ports. Nothing was requested")
    return f"auth.{a.goatnet}.{zone}"


def same_goatnet(a, auth_host):
    """GB-556 unless the Kratos on loopback is the marked lab's own: the public base URL it puts in a login
    flow's action is https://auth.<goatnet>.<zone>/. Reads one login flow; writes nothing."""
    code, flow = call("GET", f"{a.kratos_public}/self-service/login/api")
    action = ((flow or {}).get("ui") or {}).get("action", "") if code == 200 else ""
    served = urllib.parse.urlparse(action).hostname or ""
    if served != auth_host:
        raise Refused(f"GB-556: the Kratos at {a.kratos_public} serves {served or f'no login flow (HTTP {code})'}, "
                      f"not {auth_host}, the marked lab goatnet's: it is another goatnet's Kratos. Nothing was written")


def find(admin, email):
    code, found = call("GET", f"{admin}/admin/identities?credentials_identifier={urllib.parse.quote(email)}")
    if code != 200:
        raise Refused(f"Kratos admin API answered {code} to the identity lookup")
    return found or []


def totp_now(secret):
    key = base64.b32decode(secret, casefold=True)
    mac = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return "%06d" % ((struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1000000)


def sign_in(public, email, password):
    """A session token for email at the public port."""
    code, flow = call("GET", f"{public}/self-service/login/api")
    if code != 200:
        raise Refused(f"the public login flow answered {code}")
    code, login = call("POST", f"{public}/self-service/login?flow={flow['id']}",
                       {"method": "password", "identifier": email, "password": password})
    token = (login or {}).get("session_token")
    if code != 200 or not token:
        raise Refused(f"the public password sign-in answered {code}")
    return token


def enrol_totp(public, token):
    code, flow = call("GET", f"{public}/self-service/settings/api", token=token)
    if code != 200:
        raise Refused(f"TOTP enrolment: the settings flow answered {code}")
    secret = next(((n.get("attributes", {}).get("text") or {}).get("text", "")
                   for n in flow.get("ui", {}).get("nodes", [])
                   if n.get("attributes", {}).get("id") == "totp_secret_key"), "")
    if not secret:
        raise Refused("TOTP enrolment: the settings flow offered no TOTP secret (is totp enabled in kratos.yaml?)")
    code, _ = call("POST", f"{public}/self-service/settings?flow={flow['id']}",
                   {"method": "totp", "totp_code": totp_now(secret)}, token=token)
    if code != 200:
        raise Refused(f"TOTP enrolment: Kratos refused the TOTP code ({code})")
    return secret


def seed(a):
    """Create the identity with no group, prove the public port is the same Kratos by signing it in there,
    and only then give it PLATFORM-ADMIN: a mismatch deletes it, so no privileged identity ever exists on
    a Kratos the public check did not cover. Kratos's admin port does not serve a login flow itself (it
    redirects to the public base URL), so the flow read cannot tie the two ports; the sign-in does."""
    if os.path.lexists(a.out):
        raise Refused(f"{a.out} exists; seed writes a new file only")
    if find(a.kratos_admin, a.email):
        raise Refused(f"{a.email} already exists; remove it first")
    password = secrets.token_urlsafe(24)
    held = "it holds no group"
    code, ident = call("POST", f"{a.kratos_admin}/admin/identities", {
        "schema_id": "default", "state": "active",
        "traits": {"email": a.email, "name": a.email},
        "metadata_public": {"groups": []},
        "metadata_admin": TAG,
        "credentials": {"password": {"config": {"password": password}}},
        "verifiable_addresses": [{"value": a.email, "via": "email", "verified": True, "status": "completed"}],
    })
    if code not in (200, 201) or not (ident or {}).get("id"):
        raise Refused(f"Kratos admin API answered {code} to the identity create")
    try:
        try:
            token = sign_in(a.kratos_public, a.email, password)
            code, who = call("GET", f"{a.kratos_public}/sessions/whoami", token=token)
            same = code == 200 and ((who or {}).get("identity") or {}).get("id") == ident["id"]
        except Refused:
            same = False
        if not same:
            raise Refused(f"GB-556: the identity {ident['id']} made at {a.kratos_admin} cannot sign in at "
                          f"{a.kratos_public}: the admin and public ports are not one Kratos. It held no group and "
                          "is removed")
        held = f"it may HOLD {GROUP}"  # the PATCH is sent; whether it landed is not known until it answers
        code, _ = call("PATCH", f"{a.kratos_admin}/admin/identities/{ident['id']}",
                       [{"op": "replace", "path": "/metadata_public", "value": {"groups": [GROUP]}}])
        held = f"it HOLDS {GROUP}" if code == 200 else held
        if code != 200:
            raise Refused(f"Kratos admin API answered {code} to the group PATCH")
        secret = enrol_totp(a.kratos_public, token)
        fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"seeded_by": TAG["seeded_by"], "email": a.email, "identity_id": ident["id"], "group": GROUP,
                       "password": password, "totp_secret": secret}, f, indent=2)
            f.write("\n")
    except BaseException:
        try:
            code, _ = call("DELETE", f"{a.kratos_admin}/admin/identities/{ident['id']}")
            why = None if code in (204, 404) else f"Kratos answered {code}"
        except (OSError, http.client.HTTPException) as e:
            why = f"the delete failed: {e!r}"
        if why:
            print(f"seed-platform-admin: could not remove the half-made identity {ident['id']} ({a.email}), and "
                  f"{held}: {why}; remove it with `seed-platform-admin.py remove`", file=sys.stderr)
        raise
    print(f"seed-platform-admin: {a.email} ({ident['id']}) is a {GROUP} with password and TOTP; "
          f"its secrets are in {a.out} (0600)", file=sys.stderr)


def own_secrets_file(path, email):
    """True when path parses as the secrets file this tool wrote for email."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return False
    return (isinstance(doc, dict) and doc.get("seeded_by") == TAG["seeded_by"] and doc.get("email") == email
            and {"identity_id", "password", "totp_secret"} <= doc.keys())


def remove(a):
    if a.out and os.path.lexists(a.out) and not own_secrets_file(a.out, a.email):
        raise Refused(f"{a.out} is not this tool's secrets file for {a.email}; nothing was removed")
    found = find(a.kratos_admin, a.email)
    foreign = [i["id"] for i in found if (i.get("metadata_admin") or {}).get("seeded_by") != TAG["seeded_by"]]
    if foreign:
        raise Refused(f"{a.email} is held by identity {', '.join(foreign)}, which this tool did not seed; it is left alone")
    if not found:
        print(f"seed-platform-admin: none to remove for {a.email}", file=sys.stderr)
    for ident in found:
        code, _ = call("DELETE", f"{a.kratos_admin}/admin/identities/{ident['id']}")
        if code not in (204, 404):
            raise Refused(f"Kratos admin API answered {code} to the delete of {ident['id']}")
        print(f"seed-platform-admin: removed {a.email} ({ident['id']})", file=sys.stderr)
    if a.out and os.path.lexists(a.out):
        os.remove(a.out)
        print(f"seed-platform-admin: removed {a.out}", file=sys.stderr)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("seed", "remove"):
        p = sub.add_parser(name)
        p.add_argument("--email", required=True)
        p.add_argument("--checkout", required=True, help="the goatnet's checkout, the one its founder was built from")
        p.add_argument("--goatnet", required=True)
        p.add_argument("--kratos-admin", default="http://127.0.0.1:4434")
        p.add_argument("--kratos-public", default="http://127.0.0.1:4433")
        p.add_argument("--out", required=(name == "seed"))
    a = ap.parse_args(argv)
    if not a.email.endswith("@example.org"):
        print("seed-platform-admin: only an @example.org address: the identity is synthetic", file=sys.stderr)
        return 2
    try:
        same_goatnet(a, lab_only(a))
        (seed if a.cmd == "seed" else remove)(a)
    except Refused as e:
        print(f"seed-platform-admin: {e}", file=sys.stderr)
        return 1
    except (OSError, http.client.HTTPException) as e:
        print(f"seed-platform-admin: Kratos could not be reached or answered no HTTP: {e!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
