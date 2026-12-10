#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Writes recorded-requests.json: the raw requests the differential test sends to
door_admit.py and to the Go door-admit. Run from this directory after changing a case:
    python3 make_corpus.py > recorded-requests.json
"""
import base64
import json


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def jwt(claims):
    # The differential test encodes each token at run time (a JWT header and payload
    # in base64url, signature "sig"), so no token-shaped string sits in the corpus.
    return "<<jwt " + json.dumps(claims, separators=(",", ":")) + " jwt>>"


def expanded_len(b):
    """The length of b once the test has expanded each <<jwt ... jwt>> into a token."""
    import re
    return len(re.sub(rb"<<jwt (.*?) jwt>>",
                      lambda m: ".".join([b64(b'{"alg":"RS256"}'), b64(m.group(1)), b64(b"sig")]).encode(), b))


def req(method, path, headers=(), body=b"", close=True):
    lines = [f"{method} {path} HTTP/1.1", "Host: door.zagros.example"] + list(headers)
    if close:
        lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def auth(claims):
    return f"Authorization: Bearer {jwt(claims)}"


IN = auth({"aff": {"id": "nation-b-air"}, "email": "in@example.org"})
OUT = auth({"aff": {"id": "other"}, "email": "out@example.org"})
SMUGGLED = b"GET /smuggled HTTP/1.1\r\nHost: x\r\n" + IN.encode() + b"\r\n\r\n"

CASES = [
    # Admitted.
    ("admit: organization named in the rule", req("GET", "/", [auth({"aff": {"id": "org-alpha"}})])),
    ("admit: organization expanded from a nation", req("GET", "/wiki/Page?x=1&y=2", [IN])),
    ("admit: group", req("GET", "/", [auth({"aff": {"id": "other"}, "groups": ["X", "SITE-PLATFORM-ADMIN"]})])),
    ("admit: groups as one string", req("GET", "/", [auth({"groups": "SITE-PLATFORM-ADMIN"})])),
    ("admit: two groups match, the first in order is the reason",
     req("GET", "/", [auth({"groups": ["SITE-PLATFORM-ADMIN", "OPS"]})])),
    ("admit: e-mail, case and spaces ignored", req("GET", "/", [auth({"email": "  person@EXAMPLE.org "})])),
    ("admit: organization wins over a refused e-mail", req("GET", "/", [auth({"aff": {"id": "org-alpha-data"}, "email": "x@y.z"})])),
    ("admit: lower-case bearer", req("GET", "/", [IN.replace("Bearer", "bearer")])),
    ("admit: POST keeps repeated headers and the body",
     req("POST", "/x", [IN, "X-Multi: one", "X-Multi: two", "Content-Type: text/plain", "Content-Length: 5"], b"hello")),
    ("admit: PUT with an empty body", req("PUT", "/x", [IN, "Content-Length: 0"])),
    ("admit: HEAD", req("HEAD", "/", [IN])),
    ("admit: DELETE", req("DELETE", "/item/7", [IN])),
    ("admit: OPTIONS", req("OPTIONS", "/", [IN])),
    ("admit: PATCH with a body", req("PATCH", "/x", [IN, "Content-Length: 2"], b"{}")),
    ("admit: Proxy-Authorization and Upgrade are not forwarded",
     req("GET", "/", [IN, "Proxy-Authorization: Basic eDp5", "Upgrade: websocket", "TE: trailers"])),
    # Refused by the rule.
    ("refuse: organization not admitted", req("GET", "/", [OUT])),
    ("refuse: no token", req("GET", "/")),
    ("refuse: no token, the forwarded e-mail is shown", req("GET", "/", ["X-Forwarded-Email: who@example.org"])),
    ("refuse: the refusal page escapes the caller", req("GET", "/", ["X-Forwarded-Email: <script>alert(1)</script>"])),
    ("refuse: the refusal page escapes quotes and ampersands", req("GET", "/", ["X-Forwarded-Email: a\"b'c&d&#39;e"])),
    ("refuse: Basic, not Bearer", req("GET", "/", ["Authorization: Basic eDp5"])),
    ("refuse: a token of two parts", req("GET", "/", ["Authorization: Bearer a.b"])),
    ("refuse: payload JSON null", req("GET", "/", ["Authorization: Bearer a.bnVsbA.c"])),
    ("refuse: payload a JSON list", req("GET", "/", ["Authorization: Bearer a.W10.c"])),
    ("refuse: payload a JSON string", req("GET", "/", ["Authorization: Bearer a.IngiCg.c"])),
    ("refuse: payload not JSON", req("GET", "/", [f"Authorization: Bearer a.{b64(b'not json')}.c"])),
    ("refuse: aff is not an object", req("GET", "/", [auth({"aff": "org-alpha"})])),
    ("refuse: groups do not match", req("GET", "/", [auth({"aff": {"id": "other"}, "groups": ["NOT-ADMITTED"]})])),
    ("refuse: e-mail not on the list", req("GET", "/", [auth({"email": "nobody@example.org"})])),
    ("refuse: claims without aff", req("GET", "/", [auth({"sub": "abc"})])),
    ("refuse: a refused POST's body is not read as a second request",
     req("POST", "/", [OUT, f"Content-Length: {expanded_len(SMUGGLED)}"], SMUGGLED, close=False)),
    ("refuse: a refused upload still reads the refusal",
     req("POST", "/upload", [OUT, "Content-Length: 300000"], b"x" * 300000, close=False)),
    # Refused before the rule.
    ("parse: chunked body is refused and not read as a second request",
     req("POST", "/", [IN, "Transfer-Encoding: chunked"], b"0\r\n\r\n" + SMUGGLED, close=False)),
    ("parse: Content-Length over the limit", req("POST", "/", [IN, "Content-Length: 99999999999999"])),
    ("parse: negative Content-Length", req("POST", "/", [IN, "Content-Length: -1"])),
    ("parse: Content-Length not a number", req("POST", "/", [IN, "Content-Length: abc"])),
    ("parse: two different Content-Lengths", req("POST", "/", [IN, "Content-Length: 1", "Content-Length: 2"], b"ab")),
    ("parse: absolute-form target", req("GET", "http://evil.example/", [IN])),
    ("parse: target starting with two slashes", req("GET", "//evil.example/", [IN])),
    ("parse: health check", req("GET", "/door-admit/healthz", close=False)),
    ("parse: health check with a body closes the connection",
     req("POST", "/door-admit/healthz", [f"Content-Length: {expanded_len(SMUGGLED)}"], SMUGGLED, close=False)),
    ("parse: health path with a query goes through the rule", req("GET", "/door-admit/healthz?x", [OUT])),
    ("parse: method not served", req("TRACE", "/", [IN])),
]

print(json.dumps([{"name": n, "raw": r.decode("latin-1")} for n, r in CASES], indent=1))
