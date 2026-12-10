#!/usr/bin/env python3
"""tap-feed.py: a steady numbered UDP feed across a network tap on the bench, and its pass reading.

Gate row J22 (docs/design/goatbuilder-v1-gate.md): a tap machine built by goatbuilder sits on
a link between a source and a far end. The source sends a steady feed; the far end counts what
arrives; the machine records what crosses it (goatrope, /var/lib/goatrope/record), counted by
ops/e2e/vm/tap-count.py. The machine is power-cycled once during the feed.

    tap-feed.py send --to HOST:PORT --rate N --seconds S --out SENT.json [--run HEX]
    tap-feed.py sink --listen HOST:PORT --run HEX --out RECEIVED.json [--seconds S]
    tap-feed.py judge --mode inline|listen --sent SENT.json --received RECEIVED.json
                      --recorded RANGES [--min-outage S]

Each datagram's payload is "goatfeed", the run's 8-byte id, a 4-byte sequence number and the
8-byte send time in nanoseconds (big-endian). It is the payload ops/e2e/vm/tap-count.py finds
in a recorded UDP datagram.

send writes, when done, the run id, the count sent and the first and last send times.
sink writes the sequence numbers that arrived, as ranges, and every gap between them with the
arrival times on either side and the send time of the datagram before it (after_sent_ns, the
sender's clock, from the payload); it writes the file again every second, so a run that is stopped
keeps what it had. It stops after --seconds, or on SIGTERM or SIGINT.

judge reads both files and the recording's ranges (tap-count.py's "port <p> seqs:" value, or
several ports' values joined by commas: the union is used) and prints one line per check and
a last line "PASS" (exit 0) or "FAIL" (exit 1); 2 when an input cannot be read.

  inline: the machine carries the link. Every datagram the far end received is in the
  recording, but for those in flight at the power cut: the machine forwarded them and lost
  their record when the power went, before its recorder had them on disk. Unrecorded datagrams
  are allowed only when all of these hold: they are one unbroken run that ends at the far end's
  last datagram before its outage; that last one's send time (the gap's after_sent_ns) falls in
  the one feed interval before the first datagram the far end lost was due (sent's first_ns
  plus its sequence number over the rate); and the first of the run was due no more than
  --cut-window-ms before that (default: one feed interval, so one datagram), a quarter interval
  of slack on each bound for the sender's scheduling. A received file without after_sent_ns
  allows none. The far end has a gap of at least --min-outage seconds (the machine was off);
  and both the far end and the recording hold datagrams from the feed's last --tail seconds
  (the link and the recording returned with no one touching them).
  listen: the link does not cross the machine. The far end received every datagram sent; the
  recording has a gap of at least --min-outage seconds, and holds datagrams from the feed's
  last --tail seconds.
"""
import argparse
import json
import os
import signal
import socket
import struct
import sys
import time

MAGIC = b"goatfeed"
HEAD = struct.Struct(">8s8sIQ")  # magic, run, seq, send time (ns)


def payload(run, seq, now_ns):
    return HEAD.pack(MAGIC, run, seq, now_ns)


def parse(data, run):
    """(seq, sent_ns) when data is a datagram of this run's feed, else None."""
    if len(data) < HEAD.size:
        return None
    magic, r, seq, sent = HEAD.unpack_from(data)
    if magic != MAGIC or r != run:
        return None
    return seq, sent


def addr(text):
    host, sep, port = text.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise argparse.ArgumentTypeError(f"{text!r} is not HOST:PORT")
    return host.strip("[]"), int(port)


def ranges(seqs):
    """Sorted sequence numbers as [[first, last], ...]."""
    out = []
    for s in sorted(set(seqs)):
        if out and s == out[-1][1] + 1:
            out[-1][1] = s
        else:
            out.append([s, s])
    return out


def ranges_text(rs):
    return ",".join(f"{a}-{b}" if a != b else str(a) for a, b in rs) or "none"


def parse_ranges(text):
    seqs = set()
    for part in text.replace(" ", "").split(","):
        if not part or part == "none":
            continue
        a, _, b = part.partition("-")
        seqs.update(range(int(a), int(b or a) + 1))
    return seqs


def write_json(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def send(a):
    run = bytes.fromhex(a.run) if a.run else os.urandom(8)
    if len(run) != 8:
        raise SystemExit("tap-feed: --run is 8 bytes, 16 hex digits")
    fam = socket.AF_INET6 if ":" in a.to[0] else socket.AF_INET
    tx = socket.socket(fam, socket.SOCK_DGRAM)
    total = int(a.rate * a.seconds)
    print(f"run {run.hex()}: {total} datagrams to {a.to[0]}:{a.to[1]} at {a.rate}/s", flush=True)
    start = time.time()
    first = last = None
    errors = 0
    for seq in range(total):
        due = start + seq / a.rate
        wait = due - time.time()
        if wait > 0:
            time.sleep(wait)
        now = time.time_ns()
        try:
            tx.sendto(payload(run, seq, now), a.to)
        except OSError:
            errors += 1  # the link is down at our end: the datagram is lost, as a cut link loses it
        first = first if first is not None else now
        last = now
    write_json(a.out, {"run": run.hex(), "sent": total, "rate": a.rate, "send_errors": errors,
                       "first_ns": first, "last_ns": last})
    print(f"sent {total} ({errors} refused by our own stack) in {time.time() - start:.1f} s")
    return 0


def sink(a):
    run = bytes.fromhex(a.run)
    fam = socket.AF_INET6 if ":" in a.listen[0] else socket.AF_INET
    rx = socket.socket(fam, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    rx.bind(a.listen)
    rx.settimeout(0.2)
    stop = []
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.append(1))
    seen = {}  # seq -> arrival ns
    sent_at = {}  # seq -> send ns, from the payload (the sender's clock)
    until = time.time() + a.seconds if a.seconds else None
    print(f"counting run {run.hex()} at {a.listen[0]}:{a.listen[1]}", flush=True)
    flushed = 0.0
    while not stop and (until is None or time.time() < until):
        try:
            data, _ = rx.recvfrom(65535)
        except socket.timeout:
            data = None
        except InterruptedError:
            continue
        if data is not None:
            got = parse(data, run)
            if got is not None:
                seen.setdefault(got[0], time.time_ns())
                sent_at.setdefault(got[0], got[1])
        if time.time() - flushed >= 1.0:
            write_json(a.out, report(run, seen, sent_at))
            flushed = time.time()
    r = report(run, seen, sent_at)
    write_json(a.out, r)
    print(f"received {r['received']} datagrams in {len(r['ranges'])} ranges; {len(r['gaps'])} gaps")
    return 0


def report(run, seen, sent_at=None):
    """The received file: ranges, and every gap with the arrival times on either side and, where
    `sent_at` knows it, the send time of the datagram before the gap (after_sent_ns)."""
    rs = ranges(seen)
    gaps = []
    for (_, b), (c, _) in zip(rs, rs[1:]):
        g = {"after": b, "before": c, "missing": c - b - 1, "seconds": round((seen[c] - seen[b]) / 1e9, 3)}
        if sent_at and b in sent_at:
            g["after_sent_ns"] = sent_at[b]
        gaps.append(g)
    return {"run": run.hex(), "received": len(seen), "ranges": rs, "gaps": gaps}


def judge(a):
    try:
        with open(a.sent) as f:
            sent = json.load(f)
        with open(a.received) as f:
            recv = json.load(f)
        recorded = parse_ranges(a.recorded)
    except (OSError, ValueError) as e:
        print(f"tap-feed judge: cannot read an input: {e}", file=sys.stderr)
        return 2
    if sent.get("run") != recv.get("run"):
        print(f"tap-feed judge: the sink counted run {recv.get('run')}, the source sent {sent.get('run')}",
              file=sys.stderr)
        return 2
    total, rate = int(sent["sent"]), float(sent["rate"])
    received = set()
    for x, y in recv["ranges"]:
        received.update(range(x, y + 1))
    checks = []

    def check(ok, text):
        checks.append(ok)
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    def longest(seqs):
        """The longest run of missing sequence numbers between two that arrived: (last before, first after, count)."""
        rs = ranges(seqs)
        best = None
        for (_, b), (c, _) in zip(rs, rs[1:]):
            if best is None or c - b - 1 > best[2]:
                best = (b, c, c - b - 1)
        return best

    def in_flight(missing):
        """When the unrecorded datagrams are the ones in flight at the power cut (the docstring's
        inline reading): (ms before the first lost datagram was due that the last of them was
        sent, ms before it that the first of them was due); else None."""
        best = longest(received)
        if not missing or best is None or best[2] / rate < a.min_outage:
            return None
        if missing != list(range(missing[0], best[0] + 1)):
            return None
        sent_ns = next((g.get("after_sent_ns") for g in recv.get("gaps", []) if g.get("after") == best[0]), None)
        if not isinstance(sent_ns, int) or not isinstance(sent.get("first_ns"), int):
            return None
        interval = 1e9 / rate
        due = sent["first_ns"] + (best[0] + 1) * interval
        before = due - sent_ns
        if not -0.25 * interval <= before <= 1.25 * interval:
            return None
        window = interval if a.cut_window_ms is None else a.cut_window_ms * 1e6
        span = due - (sent["first_ns"] + missing[0] * interval)
        return (before / 1e6, span / 1e6) if span <= window + 0.25 * interval else None

    def outage(seqs, label):
        """The longest run of missing sequence numbers inside [0, total), in seconds of feed."""
        best = longest(seqs)
        if best is None:
            check(False, f"{label}: no gap; the machine's power cycle left no outage in it")
            return None
        secs = best[2] / rate
        check(secs >= a.min_outage,
              f"{label}: outage of {best[2]} datagrams ({secs:.1f} s of feed) between {best[0]} and {best[1]}"
              f" (at least {a.min_outage:g} s)")
        return best

    def back(seqs, label):
        """The feed's last seconds arrived: what returned after the outage stayed up to the end."""
        tail = total - 1 - int(a.tail * rate)
        last = max(seqs) if seqs else -1
        check(last >= tail, f"{label}: last datagram {last}, of {total - 1} sent (within {a.tail:g} s of the end)")

    print(f"run {sent['run']}: sent {total}, far end received {len(received)}, recorded {len(recorded)}")
    if a.mode == "inline":
        missing = sorted(received - recorded)
        cut = in_flight(missing)
        if cut is not None:
            n, last = len(missing), missing[-1]
            check(True, f"every datagram the far end received is recorded but {ranges_text(ranges(missing))},"
                        f" the {'one' if n == 1 else n} in flight at the power cut: {last}, the far end's last"
                        f" before its outage, sent {cut[0]:.1f} ms before {last + 1}, the first it lost, was due"
                        + ("" if n == 1 else f"; {missing[0]}, the first of them, due {cut[1]:.1f} ms before it"
                                             f" (window {a.cut_window_ms:g} ms)"))
        else:
            check(not missing, "every datagram the far end received is recorded"
                  + ("" if not missing else f": {len(missing)} not, {ranges_text(ranges(missing)[:5])}"))
        gap = outage(received, "far end")
        if gap:
            back(received, "far end: the link returned by itself")
            back(recorded, "recording: it returned by itself")
    else:
        lost = total - len(received & set(range(total)))
        check(lost == 0, f"far end lost no datagram while the machine was off ({lost} lost)")
        gap = outage(recorded, "recording")
        if gap:
            back(recorded, "recording: it returned by itself")
    ok = all(checks) and bool(checks)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--to", type=addr, required=True)
    s.add_argument("--rate", type=float, default=50.0)
    s.add_argument("--seconds", type=float, required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--run")
    k = sub.add_parser("sink")
    k.add_argument("--listen", type=addr, required=True)
    k.add_argument("--run", required=True)
    k.add_argument("--out", required=True)
    k.add_argument("--seconds", type=float)
    j = sub.add_parser("judge")
    j.add_argument("--mode", choices=("inline", "listen"), required=True)
    j.add_argument("--sent", required=True)
    j.add_argument("--received", required=True)
    j.add_argument("--recorded", required=True)
    j.add_argument("--min-outage", type=float, default=5.0)
    j.add_argument("--cut-window-ms", type=float,
                   help="inline: how long before the first lost datagram was due the first unrecorded one may"
                        " have been due (default: one feed interval)")
    j.add_argument("--tail", type=float, default=2.0, help="seconds before the feed's end the last datagram must reach")
    a = ap.parse_args()
    if a.cmd == "send" and (a.rate <= 0 or a.seconds <= 0):
        ap.error("--rate and --seconds are positive")
    sys.exit({"send": send, "sink": sink, "judge": judge}[a.cmd](a))


if __name__ == "__main__":
    main()
