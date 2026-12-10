#!/usr/bin/env python3
"""startup-split.py: where a stand-up step's start-up goes, from the run's traces.

  startup-split.py <state dir>/standup-<site>-startup

Each file there is one step's trace, written by ops/scripts/standup-phase-run
and the layers after it (docs/design/goatbuilder-speed.md, "Where a step's
start-up goes"): one line per layer, its time and its name. This prints, for
each stretch between two layers that follow each other in a step, the number
of steps it was seen in, its median and its total in seconds; then the median
and total from the step's start (phase-run) to its first task, over the steps
that reached one. Reads only.
"""
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def read(path):
    rows = []
    for line in path.read_text().splitlines():
        t, _, layer = line.partition("\t")
        try:
            rows.append((float(t), layer))
        except ValueError:
            continue
    return rows


def main(argv):
    if len(argv) != 2 or not Path(argv[1]).is_dir():
        sys.stderr.write(__doc__)
        return 2
    gaps = defaultdict(list)
    to_first = []
    files = sorted(p for p in Path(argv[1]).iterdir() if p.is_file())
    for f in files:
        rows = read(f)
        for (t0, a), (t1, b) in zip(rows, rows[1:]):
            gaps[f"{a} -> {b}"].append(t1 - t0)
        start = next((t for t, l in rows if l == "phase-run"), None)
        first = next((t for t, l in rows if l == "first-task"), None)
        if start is not None and first is not None:
            to_first.append(first - start)
    print(f"{len(files)} steps traced")
    print(f"{'stretch':40} {'steps':>5} {'median s':>9} {'total s':>9}")
    for k, v in sorted(gaps.items(), key=lambda kv: -sum(kv[1])):
        print(f"{k:40} {len(v):5} {statistics.median(v):9.2f} {sum(v):9.1f}")
    if to_first:
        print(f"start to first task: {len(to_first)} steps, median {statistics.median(to_first):.2f} s, total {sum(to_first):.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
