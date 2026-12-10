#!/usr/bin/env python3
"""Pull only the images a host does not already hold by digest.

usage: pull-needed.py compose [-f FILE]... [--ignore-pull-failures] [SERVICE]...
       pull-needed.py image IMAGE

An image named by digest (`name@sha256:<64 hex>`) that the host already holds is
the image asked for: no registry is asked about it, so a host with no route to
a registry runs with what it was given. Any other image, a tag or a digest the
host does not hold, is pulled as before, since only the registry knows what a
tag names now.

compose: runs in the compose project's directory. Reads the services of the
project (the -f files, as `docker compose` would) from `docker compose config
--format json`, keeps the services named (all, when none are named), and runs
`docker compose [-f FILE]... pull [--ignore-pull-failures] <services>` for the
ones that need a pull; none need one, no pull runs. A service with no image
(built, not pulled) is left out, as `docker compose pull` leaves it out.

image: `docker pull IMAGE`, unless IMAGE is a digest the host holds.

Prints one line per image (`present` or `pull`), then `pulled: N`. Exits with
the pull's exit status, 0 when nothing was pulled, 2 on a usage error.
"""
import json
import re
import subprocess
import sys

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def held_by_digest(image):
    if not DIGEST.search(image):
        return False
    r = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return r.returncode == 0


def usage(msg):
    sys.stderr.write(f"pull-needed.py: {msg}\n{__doc__.splitlines()[2]}\n")
    return 2


def compose(args):
    files, pull_args, named = [], [], []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-f":
            if i + 1 >= len(args):
                return usage("-f needs a file")
            files += ["-f", args[i + 1]]
            i += 2
            continue
        if a == "--ignore-pull-failures":
            pull_args.append(a)
        elif a.startswith("-"):
            return usage(f"unknown option {a}")
        else:
            named.append(a)
        i += 1
    r = subprocess.run(["docker", "compose", *files, "config", "--format", "json"],
                       stdout=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.stderr.write("pull-needed.py: docker compose config failed\n")
        return r.returncode
    services = json.loads(r.stdout).get("services") or {}
    unknown = [s for s in named if s not in services]
    if unknown:
        sys.stderr.write(f"pull-needed.py: no such service in the project: {' '.join(unknown)}\n")
        return 1
    need = []
    for name in named or sorted(services):
        image = (services[name] or {}).get("image")
        if not image:
            continue
        if held_by_digest(image):
            print(f"present {name}: {image}")
        else:
            print(f"pull {name}: {image}")
            need.append(name)
    print(f"pulled: {len(need)}")
    if not need:
        return 0
    sys.stdout.flush()
    return subprocess.run(["docker", "compose", *files, "pull", *pull_args, *need]).returncode


def image(args):
    if len(args) != 1:
        return usage("image takes one IMAGE")
    if held_by_digest(args[0]):
        print(f"present: {args[0]}")
        print("pulled: 0")
        return 0
    print(f"pull: {args[0]}")
    print("pulled: 1")
    sys.stdout.flush()
    return subprocess.run(["docker", "pull", args[0]]).returncode


def main(argv):
    if len(argv) < 2 or argv[1] not in ("compose", "image"):
        return usage("the first argument is compose or image")
    return (compose if argv[1] == "compose" else image)(argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
