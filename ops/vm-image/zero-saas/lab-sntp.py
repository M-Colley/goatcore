#!/usr/bin/env python3
"""LAB ONLY: the zero-SaaS lab's LAN time server (README.md, "Lab arrangements").

  lab-sntp.py <address>

A goatlite with no route out reaches no public NTS server and declares a time
server on its LAN (lite.time_sources); phase 5 stops with GB-514 without one. In
the lab the laptop VM stands in for that LAN time server: lab.sh starts this on
the laptop's segment address before the clock, and its goatlite.yaml declares
that address. Each NTP client request on udp 123 gets the laptop's own clock as
a stratum-2 server reply (RFC 4330). Standard library only. Not part of goatbuilder.
"""
import socket
import struct
import sys
import time

NTP_DELTA = 2208988800  # seconds from 1900-01-01 (NTP era 0) to 1970-01-01


def ntp_ts(t: float) -> bytes:
    sec = int(t)
    return struct.pack("!II", (sec + NTP_DELTA) & 0xFFFFFFFF, int((t - sec) * (1 << 32)) & 0xFFFFFFFF)


def reply(request: bytes, received: float, now: float):
    """The server reply to one client request, or None for anything that is not one."""
    if len(request) < 48 or request[0] & 0x7 != 3:
        return None
    version = (request[0] >> 3) & 0x7
    # LI 0, the client's version, mode 4; stratum 2, poll 6, precision 2^-20;
    # root delay and dispersion 0; reference id "LAB".
    header = struct.pack("!BBbbII4s", (version << 3) | 4, 2, 6, -20, 0, 0, b"LAB\x00")
    return header + ntp_ts(received - 1) + request[40:48] + ntp_ts(received) + ntp_ts(now)


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: lab-sntp.py <address>", file=sys.stderr)
        return 2
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((argv[1], 123))
    while True:
        data, addr = s.recvfrom(1024)
        r = reply(data, time.time(), time.time())
        if r is not None:
            s.sendto(r, addr)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
