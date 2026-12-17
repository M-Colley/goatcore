#!/usr/bin/env python3
"""udp-feed.py: a numbered UDP feed on a tap VM's link, counted where a [[send]] delivers it
(ops/e2e/vm/types/goatrope.sh).

    udp-feed.py BASE --from 1a --port P --sink R [--count N] [--expect N] [--wait S] [--gap S]

sends N UDP datagrams onto the link from one far end of a hub (tap-farend.py: end 1a is
QEMU's port BASE+10, reached from BASE+11), from 198.51.100.1 to 198.51.100.2 port P, each
payload carrying this run's id and its number. A machine that taps the link and runs
decode-and-send forwards each payload to its destination; this script listens there, on
127.0.0.1 port R (the VM reaches it as 10.0.2.2:R over its management interface), and
counts the run's payloads that arrive. Exit 0 when the count is --expect (default: N) and
none of them arrived more than once."""
import argparse
import importlib.util
import os
import socket
import struct
import sys
import time
from pathlib import Path

MAGIC = b"goatudp1"


def tap_farend():
    spec = importlib.util.spec_from_file_location("tap_farend", Path(__file__).with_name("tap-farend.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def seq_of(payload, run):
    if len(payload) != 20 or payload[:8] != MAGIC or payload[8:16] != run:
        return None
    return struct.unpack(">I", payload[16:20])[0]


def bound(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", port))
    return s


def drain(sock, run, wait):
    """The number of every payload of this run that arrives, in order, repeats included."""
    seen = []
    end = time.time() + wait
    while True:
        sock.settimeout(max(0.0, end - time.time()) or 0.01)
        try:
            data = sock.recv(65535)
        except (socket.timeout, BlockingIOError):
            if time.time() >= end:
                return seen
            continue
        s = seq_of(data, run)
        if s is not None:
            seen.append(s)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("base", type=int)
    p.add_argument("--from", dest="src", required=True)
    p.add_argument("--port", type=int, required=True, help="the datagrams' UDP port on the link")
    p.add_argument("--sink", type=int, required=True, help="the send's destination port on 127.0.0.1")
    p.add_argument("--count", type=int, default=500)
    p.add_argument("--expect", type=int)
    p.add_argument("--wait", type=float, default=5.0, help="seconds to wait for the last of them")
    p.add_argument("--gap", type=float, default=0.002)
    a = p.parse_args(argv)
    tf = tap_farend()
    qsrc, msrc = tf.end_ports(a.base, a.src)
    sink = bound(a.sink)
    sink.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    tx = bound(msrc)
    run = os.urandom(8)
    print(f"run {run.hex()}: {a.count} UDP datagrams to 198.51.100.2:{a.port} from end {a.src}, "
          f"counted at the send's destination (127.0.0.1:{a.sink})", flush=True)
    seen = []
    for seq in range(a.count):
        tx.sendto(tf.udp_frame(a.port, MAGIC + run + struct.pack(">I", seq)), ("127.0.0.1", qsrc))
        time.sleep(a.gap)
        seen += drain(sink, run, 0)
    seen += drain(sink, run, a.wait)
    distinct = len(set(seen))
    print(f"sent {a.count} from end {a.src}; received {distinct} of them at the send's destination, "
          f"in {len(seen)} arrivals")
    want = a.count if a.expect is None else a.expect
    ok = distinct == want and len(seen) == distinct
    print("as expected" if ok else f"expected {want}, each once")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
