#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for pg_hello_relay's TLS hello parsing, on hand-built handshake
records: offered and key-share groups, the ServerHello's group, a
HelloRetryRequest, a handshake split across records, and the end of the
plaintext part. Run: python3 -m unittest ops/postgres/tls-groups/test_pg_hello_relay.py
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pg_hello_relay as relay  # noqa: E402

SECP256R1, SECP384R1, X25519 = 0x0017, 0x0018, 0x001D
P256_MLKEM768, X25519_MLKEM768 = 0x11EB, 0x11EC


def ext(etype, data):
    return struct.pack("!HH", etype, len(data)) + data


def client_hello(groups, shares):
    sg = struct.pack("!H", 2 * len(groups)) + b"".join(struct.pack("!H", g) for g in groups)
    ks_entries = b"".join(struct.pack("!HH", g, 4) + b"\x00" * 4 for g in shares)
    ks = struct.pack("!H", len(ks_entries)) + ks_entries
    exts = ext(43, b"\x02\x03\x04") + ext(10, sg) + ext(51, ks)
    body = (b"\x03\x03" + b"\x11" * 32 + b"\x20" + b"\x22" * 32
            + struct.pack("!H", 2) + b"\x13\x02" + b"\x01\x00"
            + struct.pack("!H", len(exts)) + exts)
    return body


def server_hello(group, retry=False):
    random = relay.HRR_RANDOM if retry else b"\x33" * 32
    key_share = struct.pack("!H", group) if retry else struct.pack("!HH", group, 4) + b"\x00" * 4
    exts = ext(43, b"\x03\x04") + ext(51, key_share)
    return (b"\x03\x03" + random + b"\x20" + b"\x22" * 32 + b"\x13\x02" + b"\x00"
            + struct.pack("!H", len(exts)) + exts)


def handshake(mtype, body):
    return bytes([mtype]) + len(body).to_bytes(3, "big") + body


def record(ctype, payload):
    return struct.pack("!BHH", ctype, 0x0303, len(payload)) + payload


class ParseTest(unittest.TestCase):
    def test_client_hello_groups_and_shares(self):
        offered, shares = relay.parse_client_hello(
            client_hello([P256_MLKEM768, SECP256R1, SECP384R1], [P256_MLKEM768]))
        self.assertEqual(offered, ["SecP256r1MLKEM768", "secp256r1", "secp384r1"])
        self.assertEqual(shares, ["SecP256r1MLKEM768"])

    def test_server_hello_group(self):
        self.assertEqual(relay.parse_server_hello(server_hello(P256_MLKEM768)),
                         (False, "SecP256r1MLKEM768", "1.3"))

    def test_hello_retry_request(self):
        self.assertEqual(relay.parse_server_hello(server_hello(SECP256R1, retry=True)),
                         (True, "secp256r1", "1.3"))

    def test_unknown_group_named_by_code(self):
        offered, _ = relay.parse_client_hello(client_hello([0x1234], []))
        self.assertEqual(offered, ["0x1234"])


class ConnectionTest(unittest.TestCase):
    def run_handshake(self, client_bytes, server_bytes):
        lines = []
        conn = relay.Connection(7, lines.append)
        conn.ssl = "S"
        to_server = relay.HandshakeReader(1, conn.client_hello)
        to_client = relay.HandshakeReader(2, conn.server_hello)
        for chunk in client_bytes:
            to_server.feed(chunk)
        for chunk in server_bytes:
            to_client.feed(chunk)
        conn.emit()
        return lines

    def test_direct_hybrid(self):
        lines = self.run_handshake(
            [record(22, handshake(1, client_hello([P256_MLKEM768, SECP256R1], [P256_MLKEM768])))],
            [record(22, handshake(2, server_hello(P256_MLKEM768))), record(20, b"\x01"),
             record(23, b"\x00" * 40)])
        self.assertEqual(lines, ["conn=7 ssl=S offered=SecP256r1MLKEM768,secp256r1 "
                                 "shares=SecP256r1MLKEM768 retry=- group=SecP256r1MLKEM768 tls=1.3"])

    def test_retry_then_classical(self):
        first = client_hello([X25519, SECP256R1], [X25519])
        second = client_hello([X25519, SECP256R1], [SECP256R1])
        lines = self.run_handshake(
            [record(22, handshake(1, first)), record(20, b"\x01"), record(22, handshake(1, second))],
            [record(22, handshake(2, server_hello(SECP256R1, retry=True))), record(20, b"\x01"),
             record(22, handshake(2, server_hello(SECP256R1))), record(23, b"\x00" * 40)])
        self.assertEqual(lines, ["conn=7 ssl=S offered=X25519,secp256r1 shares=X25519 "
                                 "retry=secp256r1 group=secp256r1 tls=1.3"])

    def test_split_across_reads_and_records(self):
        msg = handshake(1, client_hello([P256_MLKEM768], [P256_MLKEM768]))
        data = record(22, msg[:20]) + record(22, msg[20:])
        lines = self.run_handshake([data[i:i + 7] for i in range(0, len(data), 7)],
                                   [record(22, handshake(2, server_hello(P256_MLKEM768)))])
        self.assertIn("offered=SecP256r1MLKEM768 shares=SecP256r1MLKEM768", lines[0])

    def test_refused_handshake(self):
        lines = self.run_handshake(
            [record(22, handshake(1, client_hello([X25519_MLKEM768], [X25519_MLKEM768])))],
            [record(21, b"\x02\x28")])
        self.assertEqual(lines, ["conn=7 ssl=S offered=X25519MLKEM768 shares=X25519MLKEM768 "
                                 "retry=- group=- tls=-"])

    def test_line_written_once(self):
        lines = self.run_handshake(
            [record(22, handshake(1, client_hello([SECP256R1], [SECP256R1])))],
            [record(22, handshake(2, server_hello(SECP256R1)))])
        self.assertEqual(len(lines), 1)

    def test_nothing_read_after_encrypted_records(self):
        lines = []
        conn = relay.Connection(1, lines.append)
        reader = relay.HandshakeReader(2, conn.server_hello)
        reader.feed(record(23, b"\x00" * 10) + record(22, handshake(2, server_hello(SECP256R1))))
        self.assertEqual(lines, [])


if __name__ == "__main__":
    unittest.main()
