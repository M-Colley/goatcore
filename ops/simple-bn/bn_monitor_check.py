#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Health check for a boundary monitor that serves TLS (bn_monitor.py --tls-credentials).

usage: bn_monitor_check.py ADDRESS PORT CA [CLIENT_CERT CLIENT_KEY]

The monitor's certificate must verify against CA; the monitor is reached by address, so its name
is not checked. With a client certificate: GET /healthz must answer ok, printed as "ok". Without:
the monitor must refuse the request, printed as "ok: refused without a client certificate".
Anything else exits non-zero. Python standard library only.
"""
import socket
import ssl
import sys


def main(argv):
    if len(argv) not in (4, 6):
        sys.exit(__doc__.strip().splitlines()[2])
    addr, port, ca = argv[1], int(argv[2]), argv[3]
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.load_verify_locations(ca)
    with_cert = len(argv) == 6
    if with_cert:
        ctx.load_cert_chain(argv[4], argv[5])
    request = f"GET /healthz HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\r\n".encode()
    raw = socket.create_connection((addr, port), timeout=5)
    try:
        tls = ctx.wrap_socket(raw)  # TLS 1.3: completes before the server checks our certificate
    except ssl.SSLCertVerificationError as e:
        sys.exit(f"the monitor's certificate does not verify against {ca}: {e.verify_message}")
    except (ssl.SSLError, OSError) as e:
        sys.exit(f"no TLS 1.3 handshake with the monitor: {e}")
    reply = b""
    try:
        with tls:
            tls.sendall(request)
            while chunk := tls.recv(4096):
                reply += chunk
    except (ssl.SSLError, OSError) as e:
        if with_cert:
            sys.exit(f"the monitor refused the check certificate: {e}")
        reply = b""
    if not with_cert:
        if reply:
            sys.exit("the monitor answered a request without a client certificate")
        print("ok: refused without a client certificate")
        return
    if reply.split(b"\r\n", 1)[0].split(b" ")[1:2] == [b"200"] and reply.rstrip().endswith(b"ok"):
        print("ok")
        return
    sys.exit(f"unexpected answer: {reply[:80]!r}")

if __name__ == "__main__":
    main(sys.argv)
