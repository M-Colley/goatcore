#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""pg_hello_relay: a TCP relay for Postgres connections that records the TLS
key-exchange groups each connection offers and ends on.

    pg_hello_relay.py --listen HOST:PORT --upstream HOST:PORT --log FILE

Every byte is passed through unchanged. The relay reads the Postgres
SSLRequest and the server's one-byte answer, then the plaintext TLS handshake
records until the first encrypted one: each ClientHello's supported_groups and
key_share groups, and each ServerHello's chosen group. A ServerHello whose
random is the HelloRetryRequest value is recorded as a retry. It appends one
line per connection to --log, at the connection's final ServerHello or, for
one that never reaches it, when it closes:

    conn=3 ssl=S offered=SecP256r1MLKEM768,secp256r1,secp384r1
        shares=SecP256r1MLKEM768 retry=- group=SecP256r1MLKEM768 tls=1.3

(one line in the file). ssl= is the server's answer to the SSLRequest (S, N,
or - when the client sent none); offered= and shares= come from the first
ClientHello; retry= is the group a HelloRetryRequest asked for, or -;
group= is the group of the final ServerHello, or - when the handshake did not
reach one. Python 3.9 or later, standard library only (it runs inside the
postgres-spock image).
"""
import argparse
import socket
import struct
import threading

SSL_REQUEST = 80877103
GSSENC_REQUEST = 80877104

# IANA TLS Supported Groups, named as OpenSSL names them.
GROUPS = {
    0x0017: "secp256r1",
    0x0018: "secp384r1",
    0x0019: "secp521r1",
    0x001D: "X25519",
    0x001E: "X448",
    0x0100: "ffdhe2048",
    0x0101: "ffdhe3072",
    0x0102: "ffdhe4096",
    0x0103: "ffdhe6144",
    0x0104: "ffdhe8192",
    0x0200: "MLKEM512",
    0x0201: "MLKEM768",
    0x0202: "MLKEM1024",
    0x11EB: "SecP256r1MLKEM768",
    0x11EC: "X25519MLKEM768",
    0x11ED: "SecP384r1MLKEM1024",
    0x6399: "X25519Kyber768Draft00",
}

# SHA-256 of "HelloRetryRequest" (RFC 8446 section 4.1.3).
HRR_RANDOM = bytes.fromhex(
    "cf21ad74e59a6111be1d8c021e65b891c2a211167abb8c5e079e09e2c8a8339c")

EXT_SUPPORTED_GROUPS = 10
EXT_SUPPORTED_VERSIONS = 43
EXT_KEY_SHARE = 51


def group_name(code):
    return GROUPS.get(code, "0x%04x" % code)


def _extensions(body, off):
    """Yields (type, data) for each extension starting at body[off]."""
    if off + 2 > len(body):
        return
    (total,) = struct.unpack_from("!H", body, off)
    off += 2
    end = min(off + total, len(body))
    while off + 4 <= end:
        etype, elen = struct.unpack_from("!HH", body, off)
        off += 4
        yield etype, body[off:off + elen]
        off += elen


def parse_client_hello(body):
    """body: the ClientHello message without its 4-byte handshake header.
    Returns (offered groups, key share groups) as lists of names."""
    off = 2 + 32  # legacy_version, random
    off += 1 + body[off]  # session id
    (n,) = struct.unpack_from("!H", body, off)
    off += 2 + n  # cipher suites
    off += 1 + body[off]  # compression methods
    offered, shares = [], []
    for etype, data in _extensions(body, off):
        if etype == EXT_SUPPORTED_GROUPS and len(data) >= 2:
            (n,) = struct.unpack_from("!H", data, 0)
            for i in range(2, 2 + n - 1, 2):
                offered.append(group_name(struct.unpack_from("!H", data, i)[0]))
        elif etype == EXT_KEY_SHARE and len(data) >= 2:
            (n,) = struct.unpack_from("!H", data, 0)
            i = 2
            while i + 4 <= 2 + n:
                g, klen = struct.unpack_from("!HH", data, i)
                shares.append(group_name(g))
                i += 4 + klen
    return offered, shares


def parse_server_hello(body):
    """body: the ServerHello message without its handshake header.
    Returns (is_retry, group name or None, TLS version string)."""
    random = body[2:34]
    off = 34
    off += 1 + body[off]  # session id
    off += 2 + 1  # cipher suite, compression method
    group, version = None, "1.2"
    for etype, data in _extensions(body, off):
        if etype == EXT_KEY_SHARE and len(data) >= 2:
            group = group_name(struct.unpack_from("!H", data, 0)[0])
        elif etype == EXT_SUPPORTED_VERSIONS and len(data) >= 2:
            if struct.unpack_from("!H", data, 0)[0] == 0x0304:
                version = "1.3"
    return random == HRR_RANDOM, group, version


class HandshakeReader:
    """Reads one direction's TLS records until the first one that is not
    plaintext handshake or change_cipher_spec, and hands each complete
    handshake message of type `want` to `on_message`."""

    def __init__(self, want, on_message):
        self.want = want
        self.on_message = on_message
        self.records = b""
        self.messages = b""
        self.done = False

    def feed(self, data):
        if self.done:
            return
        self.records += data
        while len(self.records) >= 5:
            ctype, _, rlen = struct.unpack_from("!BHH", self.records, 0)
            if len(self.records) < 5 + rlen:
                return
            frag = self.records[5:5 + rlen]
            self.records = self.records[5 + rlen:]
            if ctype == 20:  # change_cipher_spec, sent around a retry
                continue
            if ctype != 22:  # alert or application data: the plaintext part is over
                self.done = True
                return
            self.messages += frag
            while len(self.messages) >= 4:
                mtype = self.messages[0]
                mlen = int.from_bytes(self.messages[1:4], "big")
                if len(self.messages) < 4 + mlen:
                    break
                body = self.messages[4:4 + mlen]
                self.messages = self.messages[4 + mlen:]
                if mtype == self.want:
                    self.on_message(body)


class Connection:
    def __init__(self, number, write=None):
        self.number = number
        self.write = write
        self.written = False
        self.ssl = "-"
        self.offered = None
        self.shares = None
        self.retry = "-"
        self.group = "-"
        self.version = "-"
        self.lock = threading.Lock()

    def client_hello(self, body):
        offered, shares = parse_client_hello(body)
        with self.lock:
            if self.offered is None:
                self.offered, self.shares = offered, shares

    def server_hello(self, body):
        is_retry, group, version = parse_server_hello(body)
        with self.lock:
            if is_retry:
                self.retry = group or "?"
            else:
                self.group = group or "-"
                self.version = version
        if not is_retry:
            self.emit()

    def emit(self):
        """Writes the connection's line once: at its final ServerHello, which
        a long-lived replication connection reaches long before it closes, or
        at close for a connection that never got one."""
        with self.lock:
            if self.written or self.write is None:
                return
            self.written = True
            line = self.line()
        self.write(line)

    def line(self):
        return "conn=%d ssl=%s offered=%s shares=%s retry=%s group=%s tls=%s" % (
            self.number, self.ssl, ",".join(self.offered or []) or "-",
            ",".join(self.shares or []) or "-", self.retry, self.group,
            self.version)


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return buf
        buf += chunk
    return buf


def pump(src, dst, reader):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            if reader is not None:
                reader.feed(data)
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (dst, src):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def handle(client, upstream, conn):
    try:
        server = socket.create_connection(upstream)
    except OSError:
        client.close()
        return
    try:
        # Startup: a request is 8 bytes, length 8 and a code. libpq sends a
        # GSSENCRequest first when it may use GSSAPI, then an SSLRequest.
        while True:
            head = recv_exact(client, 8)
            if len(head) < 8:
                return
            length, code = struct.unpack("!II", head)
            if length != 8 or code not in (SSL_REQUEST, GSSENC_REQUEST):
                server.sendall(head)  # a StartupMessage: no TLS on this connection
                break
            server.sendall(head)
            answer = recv_exact(server, 1)
            client.sendall(answer)
            if code == SSL_REQUEST:
                conn.ssl = answer.decode("ascii", "replace") or "-"
                break
        to_server = HandshakeReader(1, conn.client_hello) if conn.ssl == "S" else None
        to_client = HandshakeReader(2, conn.server_hello) if conn.ssl == "S" else None
        t = threading.Thread(target=pump, args=(client, server, to_server), daemon=True)
        t.start()
        pump(server, client, to_client)
        t.join(timeout=5)
    finally:
        for s in (client, server):
            try:
                s.close()
            except OSError:
                pass
        conn.emit()


def address(text):
    host, _, port = text.rpartition(":")
    return host, int(port)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--listen", required=True, type=address)
    ap.add_argument("--upstream", required=True, type=address)
    ap.add_argument("--log", required=True)
    args = ap.parse_args()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(args.listen)
    listener.listen(64)
    log_lock = threading.Lock()

    def write(line):
        with log_lock:
            with open(args.log, "a") as f:
                f.write(line + "\n")

    number = 0
    while True:
        client, _ = listener.accept()
        number += 1
        threading.Thread(
            target=handle,
            args=(client, args.upstream, Connection(number, write)),
            daemon=True).start()


if __name__ == "__main__":
    main()
