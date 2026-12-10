#!/usr/bin/env python3
"""node-link.py: a real machine on the founder lab's LAN segment (ops/e2e/vm/founder.sh
--node-address).

founder.sh's VMs share one Ethernet segment, 10.88.0.0/24: QEMU socket netdevs on a
multicast group on the run's host's loopback, one Ethernet frame a datagram. A real
machine joins that segment through two ends of this script, one frame a UDP datagram
between them, with no root and no bridge on the run's host:

    node-link.py segment --group 230.0.0.1:PORT --node ADDRESS:PORT --listen ADDRESS:PORT

runs on the run's host. It joins the group and sends every frame on the segment to
--node, and puts every datagram from --node's address on the segment. Datagrams from
any other address are dropped and counted.

    node-link.py tap --dev lan0 --mac MAC --address A.B.C.D/N --peer ADDRESS:PORT --listen ADDRESS:PORT

runs on the machine, as root (founder.sh installs it as the unit goat-lab-link). It
makes the tap device --dev with --mac and --address, and carries frames between it and
--peer, the segment end. Datagrams from any other address are dropped and counted.

    node-link.py unit --script PATH --dev lan0 --mac MAC --address A.B.C.D/N --peer ADDRESS:PORT --port PORT

prints the systemd unit that runs the tap end from --script at boot, and again when it
stops, listening on --port.

Both ends print what they carried when they stop (SIGTERM or SIGINT). Exit 0; 2 for a
usage error or an end that could not start. LAB ONLY: the frames cross the network
between the two ends unencrypted, as the segment's frames cross the host's loopback."""
import argparse
import fcntl
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading

TUNSETIFF = 0x400454CA
IFF_TAP = 0x0002
IFF_NO_PI = 0x1000


def fail(msg):
    print(f"node-link: {msg}", file=sys.stderr)
    raise SystemExit(2)


def endpoint(text):
    m = re.fullmatch(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})", text or "")
    if not m or not 0 < int(m.group(2)) < 65536:
        fail(f"an endpoint is <IPv4 address>:<port>, not {text!r}")
    try:
        socket.inet_aton(m.group(1))
    except OSError:
        fail(f"an endpoint is <IPv4 address>:<port>, not {text!r}")
    return m.group(1), int(m.group(2))


def mac(text):
    if not re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", text or ""):
        fail(f"a MAC is six lower-case hex pairs, such as 52:54:00:00:09:02, not {text!r}")  # opsec-allow: QEMU's own prefix
    return text


def cidr(text):
    m = re.fullmatch(r"(\d{1,3}(?:\.\d{1,3}){3})/(\d{1,2})", text or "")
    if not m or int(m.group(2)) > 32:
        fail(f"an address is <IPv4 address>/<prefix>, such as 10.88.0.9/24, not {text!r}")
    return text


def unit(script, dev, hw, address, peer, port):
    """The systemd unit that runs the tap end on the machine, at boot and again if it stops."""
    return (
        "[Unit]\n"
        "Description=goat founder lab: this machine on the lab's LAN segment (ops/e2e/vm/node-link.py; LAB ONLY)\n"
        "Wants=network-online.target\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        f"ExecStart=/usr/bin/python3 {script} tap --dev {dev} --mac {hw} --address {address} --peer {peer} --listen 0.0.0.0:{port}\n"
        "Restart=always\n"
        "RestartSec=2\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def stop_on_signal():
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    return stop


def relay_segment(group, seg_port, node, listen, stop, counts):
    """The run's host: the segment's multicast group <-> one UDP peer, the machine."""
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    rx.bind((group, seg_port))
    rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                  struct.pack("4s4s", socket.inet_aton(group), socket.inet_aton("127.0.0.1")))
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    tx.bind(("127.0.0.1", 0))
    tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
    tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    own = tx.getsockname()
    nd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    nd.bind(listen)
    try:
        while not stop.is_set():
            try:
                ready, _, _ = select.select([rx, nd], [], [], 0.5)
            except InterruptedError:
                continue
            if rx in ready:
                data, src = rx.recvfrom(65535)
                if src != own:  # its own frame, heard on the group
                    send(nd, data, node, counts, "to")
            if nd in ready:
                data, src = nd.recvfrom(65535)
                if src[0] != node[0]:
                    drop(counts, src[0])
                else:
                    send(tx, data, (group, seg_port), counts, "from")
    finally:
        for s in (rx, tx, nd):
            s.close()


def relay_tap(fd, udp, peer, stop, counts):
    """The machine: the tap device's file descriptor <-> the segment end."""
    while not stop.is_set():
        try:
            ready, _, _ = select.select([fd, udp], [], [], 0.5)
        except InterruptedError:
            continue
        if fd in ready:
            send(udp, os.read(fd, 65535), peer, counts, "from")
        if udp in ready:
            data, src = udp.recvfrom(65535)
            if src[0] != peer[0]:
                drop(counts, src[0])
            else:
                try:
                    os.write(fd, data)
                    counts["to"] = counts.get("to", 0) + 1
                except OSError:
                    counts["errors"] = counts.get("errors", 0) + 1


def send(sock, data, to, counts, key):
    try:
        sock.sendto(data, to)
        counts[key] = counts.get(key, 0) + 1
    except OSError:
        counts["errors"] = counts.get("errors", 0) + 1


def drop(counts, address):
    counts["dropped"] = counts.get("dropped", 0) + 1
    counts.setdefault("dropped_from", set()).add(address)


def summary(end, counts):
    line = f"node-link {end}: {counts.get('to', 0)} frame(s) to the machine, {counts.get('from', 0)} from it"
    if counts.get("errors"):
        line += f"; {counts['errors']} send error(s)"
    if counts.get("dropped"):
        line += f"; dropped {counts['dropped']} datagram(s) from {', '.join(sorted(counts['dropped_from']))}"
    print(line, flush=True)


def open_tap(dev, hw, address):
    fd = os.open("/dev/net/tun", os.O_RDWR)
    fcntl.ioctl(fd, TUNSETIFF, struct.pack("16sH", dev.encode(), IFF_TAP | IFF_NO_PI))
    for args in (["link", "set", "dev", dev, "address", hw], ["address", "replace", address, "dev", dev],
                 ["link", "set", "dev", dev, "up"]):
        subprocess.run(["ip", *args], check=True)
    return fd


def main(argv=None):
    ap = argparse.ArgumentParser(prog="node-link.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="end", required=True)
    s = sub.add_parser("segment")
    s.add_argument("--group", required=True)
    s.add_argument("--node", required=True)
    s.add_argument("--listen", required=True)
    t = sub.add_parser("tap")
    t.add_argument("--dev", required=True)
    t.add_argument("--mac", required=True)
    t.add_argument("--address", required=True)
    t.add_argument("--peer", required=True)
    t.add_argument("--listen", required=True)
    u = sub.add_parser("unit")
    u.add_argument("--script", required=True)
    u.add_argument("--dev", required=True)
    u.add_argument("--mac", required=True)
    u.add_argument("--address", required=True)
    u.add_argument("--peer", required=True)
    u.add_argument("--port", required=True, type=int)
    a = ap.parse_args(argv)
    counts = {}
    if a.end == "unit":
        if not re.fullmatch(r"/[A-Za-z0-9._/-]+", a.script) or not re.fullmatch(r"[a-z][a-z0-9]{0,14}", a.dev):
            fail("--script is an absolute path and --dev a device name such as lan0")
        endpoint(a.peer)
        endpoint(f"0.0.0.0:{a.port}")
        print(unit(a.script, a.dev, mac(a.mac), cidr(a.address), a.peer, a.port), end="")
        return 0
    if a.end == "segment":
        group, seg_port = endpoint(a.group)
        node, listen = endpoint(a.node), endpoint(a.listen)
        stop = stop_on_signal()
        print(f"node-link segment: {a.group} <-> {a.node}, listening at {a.listen}", flush=True)
        try:
            relay_segment(group, seg_port, node, listen, stop, counts)
        except OSError as e:
            fail(f"the segment end could not start: {e}")
        summary("segment", counts)
        return 0
    if not re.fullmatch(r"[a-z][a-z0-9]{0,14}", a.dev):
        fail(f"a device name is lower-case letters and digits, such as lan0, not {a.dev!r}")
    hw, address = mac(a.mac), cidr(a.address)
    peer, listen = endpoint(a.peer), endpoint(a.listen)
    if os.geteuid() != 0:
        fail("the tap end needs root: it makes a tap device")
    try:
        fd = open_tap(a.dev, hw, address)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(listen)
    except (OSError, subprocess.CalledProcessError) as e:
        fail(f"the tap end could not start: {e}")
    stop = stop_on_signal()
    print(f"node-link tap: {a.dev} {hw} {address} <-> {a.peer}, listening at {a.listen}", flush=True)
    relay_tap(fd, udp, peer, stop, counts)
    summary("tap", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
