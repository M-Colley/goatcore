#!/usr/bin/env python3
"""tap-count.py: how much of one feed (tap-farend.py) a tap machine recorded, per port.

Run on the machine, as root: python3 - RUN PORT... < tap-count.py

Reads every pcap file under goatrope's recording directory, /var/lib/goatrope/record,
and counts the distinct frames of the feed whose run id is RUN, for each file whose
path names one of the PORTs. A frame of the feed is tap-farend.py's EtherType (the VM type) or
a UDP datagram carrying ops/e2e/bench/tap-feed.py's payload (the bench). Prints, per port,
"port <port>: <n> frames of run <RUN>" and "port <port> seqs: <ranges>" (such as 0-120,140-499,
or none), and the files it read. A file that names no port is listed, not counted."""
import os
import struct
import sys

# goatrope's default recording directory; TAP_COUNT_ROOT only for this script's own test.
ROOT = os.environ.get("TAP_COUNT_ROOT", "/var/lib/goatrope/record")
ETHERTYPE = 0x88B5
MAGIC = b"goatfeed"


def frames(path):
    with open(path, "rb") as f:
        head = f.read(24)
        if len(head) < 24:
            return
        magic = head[:4]
        if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
            end = "<"
        elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
            end = ">"
        else:
            return
        while True:
            rec = f.read(16)
            if len(rec) < 16:
                return
            incl = struct.unpack(end + "IIII", rec)[2]
            data = f.read(incl)
            if len(data) < incl:
                return
            yield data


def udp_payload(data):
    """The payload of an Ethernet frame holding a UDP datagram (IPv4, or IPv6 with no extension
    header; one 802.1Q tag allowed), else None."""
    if len(data) < 14:
        return None
    off, kind = 14, struct.unpack(">H", data[12:14])[0]
    if kind == 0x8100 and len(data) >= 18:
        off, kind = 18, struct.unpack(">H", data[16:18])[0]
    if kind == 0x0800 and len(data) >= off + 20:
        ihl = (data[off] & 0x0F) * 4
        if data[off + 9] != 17 or ihl < 20:
            return None
        return data[off + ihl + 8:]
    if kind == 0x86DD and len(data) >= off + 40:
        if data[off + 6] != 17:
            return None
        return data[off + 48:]
    return None


def seq_of(data, run):
    """The feed's sequence number in a frame: tap-farend.py's own EtherType (the VM type), or a
    UDP datagram whose payload is the feed (ops/e2e/bench/tap-feed.py, the bench)."""
    if len(data) >= 34 and struct.unpack(">H", data[12:14])[0] == ETHERTYPE:
        body = data[14:]
    else:
        body = udp_payload(data)
        if body is None:
            return None
    if len(body) < 20 or body[:8] != MAGIC or body[8:16] != run:
        return None
    return struct.unpack(">I", body[16:20])[0]


def ranges_text(seqs):
    out = []
    for s in sorted(seqs):
        if out and s == out[-1][1] + 1:
            out[-1][1] = s
        else:
            out.append([s, s])
    return ",".join(f"{a}-{b}" if a != b else str(a) for a, b in out) or "none"


def main():
    run, ports = bytes.fromhex(sys.argv[1]), sys.argv[2:]
    seen = {p: set() for p in ports}
    for d, _, names in os.walk(ROOT):
        for n in sorted(names):
            path = os.path.join(d, n)
            comps = os.path.relpath(path, ROOT).split(os.sep)
            port = next((p for p in ports if any(c == p or c.startswith((p + ".", p + "-", p + "_")) for c in comps)), None)
            count = 0
            for data in frames(path):
                s = seq_of(data, run)
                if s is not None:
                    count += 1
                    if port:
                        seen[port].add(s)
            print(f"file {os.path.relpath(path, ROOT)}: {count} frames of the feed{'' if port else ', names no port'}")
    for p in ports:
        print(f"port {p}: {len(seen[p])} frames of run {run.hex()}")
        print(f"port {p} seqs: {ranges_text(seen[p])}")


if __name__ == "__main__":
    main()
