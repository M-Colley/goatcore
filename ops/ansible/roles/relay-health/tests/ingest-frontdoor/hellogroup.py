#!/usr/bin/env python3
"""TCP relay that records the cipher suite and key exchange group of each TLS
1.3 handshake passing through it, read from the server's ServerHello (sent in
the clear). ingest-frontdoor-probe.sh puts it between Traefik and the ingest,
so the record is of Traefik's own connections.

Usage: hellogroup.py LISTEN_PORT UPSTREAM_HOST UPSTREAM_PORT
One line per ServerHello on stdout: "hello cipher=<name> group=<name> hrr=<bool>".
"""
import socket
import sys
import threading

CIPHERS = {0x1301: "TLS_AES_128_GCM_SHA256", 0x1302: "TLS_AES_256_GCM_SHA384",
           0x1303: "TLS_CHACHA20_POLY1305_SHA256"}
GROUPS = {0x0017: "P-256", 0x0018: "P-384", 0x001D: "X25519",
          0x11EB: "SecP256r1MLKEM768", 0x11EC: "X25519MLKEM768", 0x11ED: "SecP384r1MLKEM1024"}
# RFC 8446 4.1.3: a HelloRetryRequest is a ServerHello with this random.
HRR_RANDOM = bytes.fromhex("cf21ad74e59a6111be1d8c021e65b891c2a211167abb8c5e079e09e2c8a8339c")
lock = threading.Lock()


def server_hello(msg):
    """(cipher, group, hrr) from a ServerHello body, or None."""
    random, rest = msg[2:34], msg[34:]
    sid_len = rest[0]
    rest = rest[1 + sid_len:]
    cipher = int.from_bytes(rest[0:2], "big")
    ext_len = int.from_bytes(rest[3:5], "big")
    ext, group = rest[5:5 + ext_len], None
    while len(ext) >= 4:
        etype, elen = int.from_bytes(ext[0:2], "big"), int.from_bytes(ext[2:4], "big")
        if etype == 0x0033 and elen >= 2:  # key_share: selected group first
            group = int.from_bytes(ext[4:6], "big")
        ext = ext[4 + elen:]
    return cipher, group, random == HRR_RANDOM


def watch(stream):
    """Feed server-to-client bytes; report each ServerHello in the plaintext records."""
    buf = b""
    while True:
        chunk = yield
        buf += chunk
        while len(buf) >= 5:
            rtype, rlen = buf[0], int.from_bytes(buf[3:5], "big")
            if len(buf) < 5 + rlen:
                break
            record, buf = buf[5:5 + rlen], buf[5 + rlen:]
            if rtype == 22 and record[:1] == b"\x02":
                cipher, group, hrr = server_hello(record[4:])
                with lock:
                    print(f"hello cipher={CIPHERS.get(cipher, hex(cipher))} "
                          f"group={GROUPS.get(group, hex(group or 0))} hrr={hrr}", file=stream, flush=True)
            elif rtype == 23:  # application data: the handshake is encrypted from here on
                return


def pipe(src, dst, observer=None):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            if observer is not None:
                try:
                    observer.send(data)
                except StopIteration:
                    observer = None
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def main():
    listen_port, host, port = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    srv = socket.create_server(("0.0.0.0", listen_port))
    while True:
        client, _ = srv.accept()
        try:
            upstream = socket.create_connection((host, port), timeout=10)
            upstream.settimeout(None)
        except OSError as e:
            print(f"upstream {host}:{port} unreachable: {e}", file=sys.stdout, flush=True)
            client.close()
            continue
        observer = watch(sys.stdout)
        next(observer)
        threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, client, observer), daemon=True).start()


if __name__ == "__main__":
    main()
