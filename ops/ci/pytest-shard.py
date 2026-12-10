#!/usr/bin/env python3
"""The test files of one python-tests shard.

usage: pytest-shard.py <shards> <shard>   (shard counts from 1)

Reads `pytest --collect-only -q` output on stdin and prints, one per line, the
test files shard <shard> of <shards> runs. Whole files go to one shard, so a
file's fixtures and module setup run once. Files are dealt largest first (by
how many tests each holds, then by path) to the shard holding the fewest tests
so far, so the shards hold about the same number of tests and every shard gets
the same answer from the same input. Every collected file is in exactly one
shard. Exit 2 on a bad argument or when nothing was collected.
"""
import sys


def files_by_count(lines):
    counts = {}
    for line in lines:
        line = line.strip()
        if "::" not in line:
            continue
        path = line.split("::", 1)[0]
        counts[path] = counts.get(path, 0) + 1
    return counts


def deal(counts, shards):
    load = [0] * shards
    out = [[] for _ in range(shards)]
    for path, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        i = min(range(shards), key=lambda s: (load[s], s))
        out[i].append(path)
        load[i] += n
    return out, load


def main(argv):
    try:
        shards, shard = int(argv[1]), int(argv[2])
    except (IndexError, ValueError):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    if shards < 1 or not 1 <= shard <= shards:
        print(f"pytest-shard: shard {shard} of {shards}: a shard counts from 1 to the number of shards", file=sys.stderr)
        return 2
    counts = files_by_count(sys.stdin)
    if not counts:
        print("pytest-shard: no test collected on stdin (expected `pytest --collect-only -q` output)", file=sys.stderr)
        return 2
    out, load = deal(counts, shards)
    print(f"pytest-shard: shard {shard} of {shards}: {len(out[shard - 1])} files, {load[shard - 1]} of {sum(load)} tests", file=sys.stderr)
    for path in sorted(out[shard - 1]):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
