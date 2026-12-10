#!/usr/bin/env python3
"""Print, as one JSON line, what a SPIRE agent's stored SVID is.

The agent keeps what it has attested in `agent-data.json` in its data dir
(SPIRE 1.11): `svid` is the SVID chain and `bundle` the trust bundle, each a
list of base64-encoded PEM certificates. The agent uses a stored SVID that has not
expired and never attests again while it holds one; with an expired SVID, or
none, it attests with its join token.

  {"state": "absent"}                      no agent-data.json
  {"state": "unreadable", "error": "..."}  not JSON, or no certificate in it
  {"state": "no-svid"}                     the agent removed its SVID (evicted or banned)
  {"state": "expired", "spiffe_id": "...", "not_after": "..."}
  {"state": "valid", "spiffe_id": "...", "not_after": "..."}

Reads openssl for the certificate. Usage: spire-agent-svid-state.py <agent-data.json>
"""
import base64
import binascii
import json
import re
import subprocess
import sys


def say(state, **fields):
    print(json.dumps(dict(state=state, **fields)))
    sys.exit(0)


def x509(pem, *args):
    return subprocess.run(["openssl", "x509", "-noout", *args],
                          input=pem, capture_output=True, check=False)


def main(path):
    try:
        with open(path, "rb") as f:
            data = json.load(f)
    except FileNotFoundError:
        say("absent")
    except (OSError, ValueError) as e:
        say("unreadable", error=str(e))
    if not isinstance(data, dict):
        say("unreadable", error="not a JSON object")
    svid = data.get("svid") or []
    if not svid:
        say("no-svid")
    try:
        pem = base64.b64decode(svid[0], validate=True)
    except (TypeError, binascii.Error) as e:
        say("unreadable", error="svid[0]: %s" % e)
    end = x509(pem, "-enddate")
    san = x509(pem, "-ext", "subjectAltName")
    if end.returncode != 0 or san.returncode != 0:
        say("unreadable", error=(end.stderr or san.stderr).decode(errors="replace").strip())
    not_after = end.stdout.decode().strip().partition("=")[2]
    uri = re.search(r"URI:(spiffe://\S+)", san.stdout.decode())
    if not uri:
        say("unreadable", error="the SVID names no SPIFFE ID")
    # -checkend 0 exits 0 while the certificate is still valid.
    state = "valid" if x509(pem, "-checkend", "0").returncode == 0 else "expired"
    say(state, spiffe_id=uri.group(1).rstrip(","), not_after=not_after)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: spire-agent-svid-state.py <agent-data.json>")
    main(sys.argv[1])
