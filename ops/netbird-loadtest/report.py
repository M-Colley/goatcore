#!/usr/bin/env python3
"""Summarise NetBird load-test runs as one Markdown table, a column per run.

Usage: report.py <label>=<stack record dir>,<peers record dir> [...]

Each record dir is what stack/run.sh or peers/run.sh wrote to --out. Phases
come from the peers record: warm (t0..t_churn), churn (t_churn..t_quiet),
quiet (t_quiet..t_end).
"""
import csv
import os
import statistics
import sys


def tsv(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f, delimiter="\t"))


def num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def first_line(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def kv(path):
    out = {}
    if os.path.exists(path):
        for line in open(path):
            k, _, v = line.rstrip("\n").partition("\t")
            out[k] = v
    return out


def pct(vals, q):
    if not vals:
        return None
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(round(q * (len(vals) - 1))))]


def fmt(v, unit="", digits=1):
    if v is None:
        return "—"
    if isinstance(v, str):
        return v
    return f"{v:.{digits}f}{unit}"


def summarise(stack_dir, peers_dir):
    cfg = kv(os.path.join(peers_dir, "peers-config.tsv"))
    ver = kv(os.path.join(stack_dir, "stack-versions.tsv"))
    n = int(cfg.get("peers", "0") or 0)
    t0 = num(first_line(os.path.join(peers_dir, "t0")))
    tc = num(first_line(os.path.join(peers_dir, "t_churn")))
    tq = num(first_line(os.path.join(peers_dir, "t_quiet")))
    te = num(first_line(os.path.join(peers_dir, "t_end")))
    phases = {"warm": (t0, tc), "churn": (tc, tq), "quiet": (tq, te)}
    client = cfg.get("client_version") or ""
    if cfg.get("mixed_client_version"):
        client += " + " + cfg["mixed_client_version"]
    r = {"client": client, "peers": str(n), "rosenpass": cfg.get("rosenpass"),
         "pq-mlkem": cfg.get("pq_mlkem", "off"),
         "uplink": cfg.get("uplink"), "mgmt": (ver.get("netbird_mgmt_image") or "").split("@")[0].split("/")[-1]}

    st = tsv(os.path.join(stack_dir, "stack.tsv"))
    sm = tsv(os.path.join(peers_dir, "signal-messages.tsv"))
    # Clients from 0.85 log "sending offer/answer" at debug, so their journals
    # hold no send lines: no count, rather than a count of zero.
    sent_logged = any(num(m["offers"]) + num(m["answers"]) for m in sm)
    # Receipts are logged at info by every version; records before this column show none.
    recv_logged = any("received_offers" in m for m in sm)
    for ph, (a, b) in phases.items():
        rows = [x for x in st if a <= num(x["t"]) <= b]
        if len(rows) < 2:
            continue
        dt = num(rows[-1]["t"]) - num(rows[0]["t"]) or 1
        rx = num(rows[-1]["sig_rx"]) - num(rows[0]["sig_rx"])
        tx = num(rows[-1]["sig_tx"]) - num(rows[0]["sig_tx"])
        r[f"{ph}: signal in, Mbit/s"] = rx * 8 / dt / 1e6
        r[f"{ph}: signal out, Mbit/s"] = tx * 8 / dt / 1e6
        msgs = sum(num(m["offers"]) + num(m["answers"]) for m in sm if a <= num(m["t"]) < b)
        r[f"{ph}: offers and answers sent per s"] = msgs / max(b - a, 1) if sent_logged else None
        r[f"{ph}: signal bytes in per offer or answer"] = (rx / msgs) if msgs > 0 else None
        got = sum(num(m.get("received_offers")) + num(m.get("received_answers")) for m in sm if a <= num(m["t"]) < b)
        r[f"{ph}: offers and answers received per s"] = got / max(b - a, 1) if recv_logged else None
        r[f"{ph}: signal bytes in per offer or answer received"] = (rx / got) if recv_logged and got > 0 else None
        peak = 0.0
        for p, q in zip(rows, rows[1:]):
            d = num(q["t"]) - num(p["t"]) or 1
            peak = max(peak, (num(q["sig_rx"]) - num(p["sig_rx"])) * 8 / d / 1e6)
        r[f"{ph}: signal in, peak Mbit/s"] = peak
        r[f"{ph}: signal CPU % mean / peak"] = "%.0f / %.0f" % (
            statistics.mean(num(x["sig_cpu"]) for x in rows), max(num(x["sig_cpu"]) for x in rows))
        r[f"{ph}: signal memory peak, MiB"] = max(num(x["sig_mem_mib"]) for x in rows)
        r[f"{ph}: management CPU % mean / peak"] = "%.0f / %.0f" % (
            statistics.mean(num(x["mgmt_cpu"]) for x in rows), max(num(x["mgmt_cpu"]) for x in rows))
        r[f"{ph}: management memory peak, MiB"] = max(num(x["mgmt_mem_mib"]) for x in rows)

    # Messages the signal-server delivered, whole run, from its own counter.
    # outbound_full: the target peer's outbound buffer (16 messages) was full, so the message was dropped.
    outcomes = {}
    final = os.path.join(stack_dir, "signal-metrics-final.txt")
    if os.path.exists(final):
        for line in open(final):
            if line.startswith("signal_server_deliver_duration_seconds_count{") and 'outcome="' in line:
                o = line.split('outcome="', 1)[1].split('"', 1)[0]
                outcomes[o] = outcomes.get(o, 0.0) + num(line.split()[-1])
    delivered = outcomes.get("delivered", 0.0)
    if delivered:
        r["whole run: messages the signal-server delivered"] = f"{delivered:.0f}"
        r["whole run: messages dropped, target's outbound buffer full"] = f"{outcomes.get('outbound_full', 0):.0f}"
        r["whole run: messages for a peer not connected"] = f"{outcomes.get('notfound', 0):.0f}"
        if len(st) > 1:
            rx = num(st[-1]["sig_rx"]) - num(st[0]["sig_rx"])
            r["whole run: signal bytes in per delivered message"] = rx / delivered

    pr = tsv(os.path.join(peers_dir, "peers.tsv"))
    ups = {}
    evs = tsv(os.path.join(peers_dir, "events.tsv"))
    r["churn: daemons found exited at a restart event"] = str(sum(e["event"] == "daemon-gone" for e in evs))
    for e in evs:
        if e["event"] == "up":
            ups.setdefault(e["peer"], num(e["t"]))
    first_hs, full = [], []
    for peer, tu in ups.items():
        rows = sorted((x for x in pr if x["peer"] == peer and num(x["t"]) <= tc), key=lambda x: num(x["t"]))
        h = next((num(x["t"]) - tu for x in rows if num(x["connected"]) >= 1 and num(x["max_hs_age_s"], -1) >= 0), None)
        f = next((num(x["t"]) - tu for x in rows if n > 1 and num(x["connected"]) >= n - 1), None)
        if h is not None:
            first_hs.append(h)
        if f is not None:
            full.append(f)
    r["warm: peers with a handshake"] = f"{len(first_hs)} of {n}"
    r["warm: time to first handshake, median / p90 s"] = (
        "%.0f / %.0f" % (statistics.median(first_hs), pct(first_hs, 0.9)) if first_hs else "—")
    r["warm: peers reaching the full mesh"] = f"{len(full)} of {n}"
    r["warm: time to full mesh, median / p90 s"] = (
        "%.0f / %.0f" % (statistics.median(full), pct(full, 0.9)) if full else "—")
    for ph, (a, b) in phases.items():
        rows = [x for x in pr if a <= num(x["t"]) <= b]
        if not rows:
            continue
        conn = sum(num(x["connected"]) for x in rows)
        expect = len(rows) * max(n - 1, 1)
        r[f"{ph}: peer pairs connected, %"] = 100 * conn / expect
        r[f"{ph}: connected pairs past a missed rekey, %"] = (
            100 * sum(num(x["stale_hs"]) for x in rows) / conn if conn else None)
        r[f"{ph}: connected pairs quantum-resistant, %"] = (
            100 * sum(num(x["qr"]) for x in rows) / conn if conn else None)
        by_peer = {}
        for x in rows:
            by_peer.setdefault(x["peer"], []).append(x)
        r[f"{ph}: peer sample sweeps"] = str(len({x["t"] for x in rows}))
        drops = sum(max(0.0, num(v[-1]["uplink_drops"]) - num(v[0]["uplink_drops"])) for v in by_peer.values())
        # Rate over each peer's own sample span: a sweep of 50 status calls can
        # take minutes under load, so the phase length overstates the span.
        rates = [max(0.0, num(v[-1]["uplink_bytes"]) - num(v[0]["uplink_bytes"])) * 8 / 1e6
                 / (num(v[-1]["t"]) - num(v[0]["t"])) for v in by_peer.values()
                 if len(v) > 1 and num(v[-1]["t"]) > num(v[0]["t"])]
        r[f"{ph}: uplink sent per peer, Mbit/s"] = statistics.mean(rates) if rates else None
        r[f"{ph}: uplink packets dropped by the shaper"] = f"{drops:.0f}"
    pings = tsv(os.path.join(peers_dir, "ping.tsv"))
    for ph, (a, b) in phases.items():
        rows = [x for x in pings if a <= num(x["t"]) <= b]
        s = sum(num(x["sent"]) for x in rows)
        if s:
            r[f"{ph}: overlay ping loss, %"] = 100 * (1 - sum(num(x["received"]) for x in rows) / s)
    jc = kv(os.path.join(peers_dir, "journal-counts.tsv"))
    for k in ("context deadline exceeded", "failed to send", "ResourceExhausted", "message larger than max",
              "WARN.*pqkem", "rekey failed", "peer outbound channel full", "rekey attempt timed out", "panic:",
              "Main process exited"):
        if k in jc:
            r[f"client log lines: {k}"] = jc[k]
    return r


def main(argv):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    runs = []
    for a in argv:
        label, _, dirs = a.partition("=")
        s, _, p = dirs.partition(",")
        runs.append((label, summarise(s, p)))
    keys = []
    for _, r in runs:
        keys += [k for k in r if k not in keys]
    print("| Metric | " + " | ".join(lbl for lbl, _ in runs) + " |")
    print("|---|" + "---|" * len(runs))
    for k in keys:
        print(f"| {k} | " + " | ".join(fmt(r.get(k)) for _, r in runs) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
