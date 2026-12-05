#!/usr/bin/env python3
"""tap-farend.py: the far ends of a tap VM's links (ops/e2e/vm/types/network-tap.sh).

vm.sh with VM_TAP_FAREND=<base> puts two far ends, a and b, on each tap interface's
QEMU hub: UDP datagram peers on the loopback, one Ethernet frame a datagram. Hub i's
end a is QEMU's port base+10i, which this script reaches from base+10i+1; end b is
base+10i+2, reached from base+10i+3. A hub passes every frame to every other port on
it, so a frame sent from end a reaches the machine's interface and end b; a frame the
machine forwards from another interface reaches both ends.

    tap-farend.py BASE feed --from 1a --to 2a [--count N] [--expect N] [--wait S]

sends a numbered feed of N frames from one end and counts the feed's frames that
arrive at another, printing the run's id, so the machine's recording of the same feed
can be counted (tap-count.py). Exit 0 when the count is --expect (default: N).

    tap-farend.py BASE steady --from 1a --to 2a --rate R --seconds S --sent SENT.json --received RECEIVED.json

sends the feed at R frames a second for S seconds and counts it at the other end, every
gap with it, into the two files ops/e2e/bench/tap-feed.py writes (send --out, sink --out),
so that `tap-feed.py judge` reads a VM run as it reads a bench run (gate row J22: the
machine's power is cut while the feed runs).

    tap-farend.py BASE udp --from 1a --port P --payload HEX [--count N]

sends N copies of one UDP datagram, as two hosts on the link would exchange it
(documentation addresses 198.51.100.1 to 198.51.100.2, port P), from one end: what
software on the machine that reads the link, such as a decoder, then sees."""
import argparse
import json
import os
import socket
import struct
import sys
import time

ETHERTYPE = 0x88B5  # IEEE 802 local experimental: nothing else on the link uses it
MAGIC = b"goatfeed"


def end_ports(base, name):
    if len(name) != 2 or not name[0].isdigit() or name[1] not in "ab":
        raise SystemExit(f"tap-farend: an end is <hub><a|b>, such as 1a, not {name!r}")
    p = base + 10 * int(name[0]) + (0 if name[1] == "a" else 2)
    return p, p + 1  # QEMU's port, ours


def frame(run, seq):
    src = bytes.fromhex("020000000001")
    dst = bytes.fromhex("020000000002")  # an address nothing holds: a bridge floods it
    body = MAGIC + run + struct.pack(">I", seq)
    return dst + src + struct.pack(">H", ETHERTYPE) + body.ljust(46, b"\0")


SRC_IP, DST_IP = bytes([198, 51, 100, 1]), bytes([198, 51, 100, 2])


def checksum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(">%dH" % (len(b) // 2), b))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def udp_frame(port, payload, sport=40000):
    """One Ethernet frame holding an IPv4 UDP datagram from SRC_IP to DST_IP."""
    udp = struct.pack(">HHHH", sport, port, 8 + len(payload), 0) + payload
    pseudo = SRC_IP + DST_IP + struct.pack(">BBH", 0, 17, len(udp))
    udp = udp[:6] + struct.pack(">H", checksum(pseudo + udp) or 0xFFFF) + udp[8:]
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0x4000, 64, 17, 0, SRC_IP, DST_IP)
    ip = ip[:10] + struct.pack(">H", checksum(ip)) + ip[12:]
    eth = bytes.fromhex("020000000002") + bytes.fromhex("020000000001") + struct.pack(">H", 0x0800)
    return (eth + ip + udp).ljust(60, b"\0")


def send_udp(a):
    qsrc, msrc = end_ports(a.base, a.src)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.bind(("127.0.0.1", msrc))
    f = udp_frame(a.port, bytes.fromhex(a.payload))
    for _ in range(a.count):
        tx.sendto(f, ("127.0.0.1", qsrc))
        time.sleep(a.gap)
    print(f"sent {a.count} UDP datagrams to {socket.inet_ntoa(DST_IP)}:{a.port} from end {a.src}")
    return 0


def ours(data, run):
    if len(data) < 14 + 20 or struct.unpack(">H", data[12:14])[0] != ETHERTYPE:
        return None
    body = data[14:]
    if body[:8] != MAGIC or body[8:16] != run:
        return None
    return struct.unpack(">I", body[16:20])[0]


def feed(a):
    qsrc, msrc = end_ports(a.base, a.src)
    qdst, mdst = end_ports(a.base, a.dst)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.bind(("127.0.0.1", msrc))
    rx = tx if mdst == msrc else socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if rx is not tx:
        rx.bind(("127.0.0.1", mdst))
    run = os.urandom(8)
    print(f"run {run.hex()}: {a.count} frames from end {a.src}, counted at end {a.dst}", flush=True)
    seen = set()
    for seq in range(a.count):
        tx.sendto(frame(run, seq), ("127.0.0.1", qsrc))
        time.sleep(a.gap)
        seen |= drain(rx, run, 0)
    seen |= drain(rx, run, a.wait)
    print(f"sent {a.count} from end {a.src}; received {len(seen)} of them at end {a.dst}")
    want = a.count if a.expect is None else a.expect
    ok = len(seen) == want
    print("as expected" if ok else f"expected {want}")
    return 0 if ok else 1


def ranges(seqs):
    """Sorted [first, last] pairs of consecutive sequence numbers."""
    out = []
    for s in sorted(seqs):
        if out and s == out[-1][1] + 1:
            out[-1][1] = s
        else:
            out.append([s, s])
    return out


def write_json(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def steady(a):
    qsrc, msrc = end_ports(a.base, a.src)
    qdst, mdst = end_ports(a.base, a.dst)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.bind(("127.0.0.1", msrc))
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    rx.bind(("127.0.0.1", mdst))
    rx.setblocking(False)
    run = os.urandom(8)
    total = int(a.rate * a.seconds)
    print(f"run {run.hex()}: {total} frames from end {a.src} at {a.rate:g}/s, counted at end {a.dst}", flush=True)
    seen = {}  # seq -> arrival ns

    def take(until):
        while True:
            try:
                data, _ = rx.recvfrom(65535)
            except BlockingIOError:
                if time.time() >= until:
                    return
                time.sleep(0.001)
                continue
            seq = ours(data, run)
            if seq is not None:
                seen.setdefault(seq, time.time_ns())

    start = time.time()
    first = last = None
    for seq in range(total):
        take(start + seq / a.rate)
        now = time.time_ns()
        tx.sendto(frame(run, seq), ("127.0.0.1", qsrc))
        first = first if first is not None else now
        last = now
    take(time.time() + a.wait)
    write_json(a.sent, {"run": run.hex(), "sent": total, "rate": float(a.rate), "send_errors": 0,
                        "first_ns": first, "last_ns": last})
    rs = ranges(seen)
    gaps = [{"after": b, "before": c, "missing": c - b - 1, "seconds": round((seen[c] - seen[b]) / 1e9, 3)}
            for (_, b), (c, _) in zip(rs, rs[1:])]
    write_json(a.received, {"run": run.hex(), "received": len(seen), "ranges": rs, "gaps": gaps})
    longest = max(gaps, key=lambda g: g["missing"], default=None)
    print(f"sent {total} from end {a.src}; received {len(seen)} of them at end {a.dst} in {len(rs)} ranges, "
          f"{len(gaps)} gaps" + (f", the longest {longest['missing']} frames ({longest['seconds']} s)" if longest else ""))
    return 0


def drain(rx, run, wait):
    """The feed's frames waiting at rx now, and any that arrive within `wait` seconds."""
    got, until = set(), time.time() + wait
    while True:
        left = until - time.time()
        if left <= 0:
            rx.setblocking(False)  # what is queued, then return
        else:
            rx.settimeout(min(0.2, left))
        try:
            data, _ = rx.recvfrom(65535)
        except (socket.timeout, BlockingIOError):
            if time.time() >= until:
                return got
            continue
        seq = ours(data, run)
        if seq is not None:
            got.add(seq)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base", type=int)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("feed")
    f.add_argument("--from", dest="src", required=True)
    f.add_argument("--to", dest="dst", required=True)
    f.add_argument("--count", type=int, default=500)
    f.add_argument("--expect", type=int)
    f.add_argument("--wait", type=float, default=3.0)
    f.add_argument("--gap", type=float, default=0.002)
    s = sub.add_parser("steady")
    s.add_argument("--from", dest="src", required=True)
    s.add_argument("--to", dest="dst", required=True)
    s.add_argument("--rate", type=float, default=50.0)
    s.add_argument("--seconds", type=float, required=True)
    s.add_argument("--wait", type=float, default=3.0, help="seconds to keep counting after the last frame is sent")
    s.add_argument("--sent", required=True)
    s.add_argument("--received", required=True)
    u = sub.add_parser("udp")
    u.add_argument("--from", dest="src", required=True)
    u.add_argument("--port", type=int, required=True)
    u.add_argument("--payload", required=True, help="the datagram's payload, in hex")
    u.add_argument("--count", type=int, default=3)
    u.add_argument("--gap", type=float, default=0.2)
    a = ap.parse_args()
    sys.exit({"feed": feed, "steady": steady, "udp": send_udp}[a.cmd](a))


if __name__ == "__main__":
    main()
