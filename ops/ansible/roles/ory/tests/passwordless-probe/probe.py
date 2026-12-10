"""Passkeys as the first factor (ADR 1319 decision 11): what a Kratos image does.

Runs beside a Kratos that run.sh started, on its network, and prints one line
per case. Every request is plain HTTP to Kratos's public (4433) and admin
(4434) ports. Registering a real passkey needs a browser and an authenticator,
so the cases stop where Kratos offers registration.

    probe.py <seconds to wait before reading identity state>
"""
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

PUB, ADM = "http://127.0.0.1:4433", "http://127.0.0.1:4434"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(url, data=None, jar=None):
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    if jar is not None:
        # Kratos marks its cookies Secure; the probe talks plain HTTP, so it sends them itself.
        headers["Cookie"] = "; ".join(f"{c.name}={c.value}" for c in jar)
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar if jar is not None else http.cookiejar.CookieJar()), NoRedirect)
    try:
        resp = opener.open(urllib.request.Request(url, data=data, headers=headers))
        status, body = resp.status, resp.read()
    except urllib.error.HTTPError as err:
        status, body = err.code, err.read()
    try:
        return status, json.loads(body) if body else None
    except ValueError:
        return status, None


def nodes(flow):
    return (flow or {}).get("ui", {}).get("nodes", [])


def csrf(flow):
    return next((n["attributes"]["value"] for n in nodes(flow) if n["attributes"].get("name") == "csrf_token"), "")


def make_identity(email, password=None):
    body = {"schema_id": "default", "traits": {"email": email, "name": "Probe"}, "state": "active"}
    if password:
        body["credentials"] = {"password": {"config": {"password": password}}}
    status, ident = call(ADM + "/admin/identities", body)
    if status != 201:
        sys.exit(f"identity create failed: {status} {ident}")
    return ident


def main():
    wait = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    for _ in range(180):
        try:
            if call(ADM + "/admin/health/ready")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        sys.exit("kratos never became ready")

    bare = make_identity("bare@example.org")
    pw_only = make_identity("pw-only@example.org", password="probe-password-0123456")
    print("recovery addresses on a new identity:", len(bare.get("recovery_addresses") or []))

    status, login = call(PUB + "/self-service/login/browser", jar=http.cookiejar.CookieJar())
    print("login groups:", sorted({n["group"] for n in nodes(login)}))

    status, minted = call(ADM + "/admin/recovery/code", {"identity_id": bare["id"], "expires_in": "24h"})
    print("admin recovery code minted:", status == 201, "" if status == 201 else minted)
    if status == 201:
        flow_id = minted["recovery_link"].split("flow=")[1]
        jar = http.cookiejar.CookieJar()
        call(PUB + f"/self-service/recovery?flow={flow_id}", jar=jar)
        flow = call(PUB + f"/self-service/recovery/flows?id={flow_id}", jar=jar)[1]
        call(PUB + f"/self-service/recovery?flow={flow_id}",
             {"method": "code", "code": minted["recovery_code"], "csrf_token": csrf(flow)}, jar=jar)
        print("admin code signs in:", any(c.name == "ory_kratos_session" for c in jar))
        settings = call(PUB + "/self-service/settings/browser", jar=jar)[1]
        print("settings offers passkey registration:",
              any(n["attributes"].get("name") == "webauthn_register" for n in nodes(settings)))
        print("settings offers a password:", any(n["group"] == "password" for n in nodes(settings)))

    jar = http.cookiejar.CookieJar()
    flow = call(PUB + "/self-service/recovery/browser", jar=jar)[1]
    status, _ = call(PUB + f"/self-service/recovery?flow={flow['id']}",
                     {"method": "code", "email": "bare@example.org", "csrf_token": csrf(flow)}, jar=jar)
    queued = call(ADM + "/admin/courier/messages")[1] or []
    print("self-service recovery for bare@example.org: submit", status, "| courier messages queued:", len(queued))

    if wait:
        time.sleep(wait)
        states = {i["traits"]["email"]: i["state"] for i in call(ADM + "/admin/identities")[1]}
        print(f"after {wait}s: credential-less {states[bare['traits']['email']]}, password-only {states[pw_only['traits']['email']]}")


if __name__ == "__main__":
    main()
