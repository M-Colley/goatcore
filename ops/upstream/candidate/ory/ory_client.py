#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""HTTP client for the Ory candidate row (migrate-and-sign-in.sh). Standard library only.

  ory_client.py wait URL                              until URL answers 200 (60 s)
  ory_client.py seed-identity KRATOS_ADMIN EMAIL     password on stdin
  ory_client.py sign-in KRATOS_PUBLIC EMAIL           password on stdin; API login flow, then whoami
  ory_client.py seed-client HYDRA_ADMIN               with CANDIDATE_CLIENT_SECRET set: prints "<client_id>"
  ory_client.py token HYDRA_PUBLIC HYDRA_ADMIN CLIENT_ID
                                                      client secret on stdin; client_credentials, then introspection
Secrets come on stdin or in the environment, never in argv, so no process listing shows them.
Requests go straight to the URLs given: proxy settings in the environment are ignored.
Exit 0 when the step works; otherwise 1 with the reason on stderr.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# The services listen on 127.0.0.1; an inherited HTTP(S)_PROXY must not carry their secrets elsewhere.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(method, url, body=None, form=None, headers=None):
    data, h = None, dict(headers or {})
    if body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    elif form is not None:
        data, h["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
    h.setdefault("Accept", "application/json")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with _OPENER.open(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b"")[:400].decode(errors="replace")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def wait(url):
    for _ in range(60):
        try:
            if call("GET", url)[0] == 200:
                return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass  # not listening yet while the service starts; the loop's 60 s bound decides
        time.sleep(1)
    die(f"{url} did not answer 200 in 60 s")


def stdin_secret():
    v = sys.stdin.readline().rstrip("\n")
    if not v:
        die("expected the secret on stdin")
    return v


def seed_identity(admin, email):
    password = stdin_secret()
    st, r = call("POST", f"{admin}/admin/identities", body={
        "schema_id": "default", "traits": {"email": email},
        "credentials": {"password": {"config": {"password": password}}}})
    if st != 201:
        die(f"create identity: HTTP {st} {r}")


def sign_in(public, email):
    password = stdin_secret()
    st, flow = call("GET", f"{public}/self-service/login/api")
    if st != 200:
        die(f"login flow: HTTP {st} {flow}")
    st, r = call("POST", f"{public}/self-service/login?flow={flow['id']}",
                 body={"method": "password", "identifier": email, "password": password})
    if st != 200 or not r.get("session_token"):
        die(f"login: HTTP {st} {r}")
    st, who = call("GET", f"{public}/sessions/whoami", headers={"X-Session-Token": r["session_token"]})
    if st != 200 or who.get("identity", {}).get("traits", {}).get("email") != email:
        die(f"whoami: HTTP {st} {who}")


def seed_client(admin):
    # The caller makes the secret and passes it in the environment, so it is never printed.
    st, r = call("POST", f"{admin}/admin/clients", body={
        "client_name": "candidate-row", "grant_types": ["client_credentials"],
        "token_endpoint_auth_method": "client_secret_post",
        "client_secret": os.environ["CANDIDATE_CLIENT_SECRET"]})
    if st != 201:
        die(f"create client: HTTP {st} {r}")
    print(r["client_id"])


def token(public, admin, cid):
    secret = stdin_secret()
    st, r = call("POST", f"{public}/oauth2/token",
                 form={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret})
    if st != 200 or not r.get("access_token"):
        die(f"token: HTTP {st} {r}")
    st, i = call("POST", f"{admin}/admin/oauth2/introspect", form={"token": r["access_token"]})
    if st != 200 or not i.get("active") or i.get("client_id") != cid:
        die(f"introspect: HTTP {st} {i}")


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"wait": wait, "seed-identity": seed_identity, "sign-in": sign_in,
     "seed-client": seed_client, "token": token}[cmd](*args)
