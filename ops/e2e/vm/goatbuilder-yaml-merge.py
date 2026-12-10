#!/usr/bin/env python3
"""Put the VM harness's sites into the goatbuilder.yaml that `goatbuilder grow` wrote.

A goatlite has no goatbuilder.yaml, so founder.sh writes one whole for the sites it
joins. A full-preset founder already has one: grow wrote its preset, secrets store,
deploy facts and the goatnet's groups. This reads the harness's goatbuilder.yaml on
stdin and writes back into FILE: the harness's repo, components, environments and
promotion path, with each environment keeping the keys grow gave it (its transport and
groups), and grow's other top-level keys (preset, secrets, deploy) kept. Each --group
joins the first environment's groups.

Sites are written one per line, `- {name: N, role: R, joins: J, classes: {c: {}}}`, as
founder.sh writes them, because its later steps add a class by editing that line.

  goatbuilder-yaml-merge.py FILE [--group G ...] < harness.yaml
  goatbuilder-yaml-merge.py FILE --group G ...                  (no stdin: groups only)
"""
import argparse
import sys

import yaml


def flow(v):
    """A YAML flow value: a mapping as {k: v, ...}, a list as [a, b]."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {flow(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(flow(x) for x in v) + "]"
    if v is None:
        return "{}"
    return yaml.safe_dump(v, default_flow_style=True).strip().removesuffix("\n...").strip()


def merge(grown: dict, run: dict | None, groups: list[str]) -> dict:
    out = dict(grown)
    if run:
        for key in ("schema", "repo", "components", "promotion"):
            if key in run:
                out[key] = run[key]
        if "deploy" in run:
            out["deploy"] = {**(grown.get("deploy") or {}), **run["deploy"]}
        if "environments" in run:
            had = {e.get("name"): e for e in grown.get("environments") or []}
            envs = []
            for e in run["environments"]:
                base = had.get(e.get("name"), {})
                envs.append({**e, **{k: v for k, v in base.items() if k not in e and k != "sites"}})
            out["environments"] = envs
    if groups:
        env = out["environments"][0]
        env["groups"] = list(dict.fromkeys(list(env.get("groups") or []) + groups))
    return out


def write(doc: dict) -> str:
    lines = [
        "# written by goatbuilder grow from goatlite.yaml, with the sites the VM harness",
        "# (ops/e2e/vm/founder.sh) declares put in by ops/e2e/vm/goatbuilder-yaml-merge.py.",
    ]
    for key, value in doc.items():
        if key != "environments":
            lines.append(yaml.safe_dump({key: value}, sort_keys=False, default_flow_style=False).rstrip())
            continue
        lines.append("environments:")
        for env in value:
            first = True
            for k, v in env.items():
                if k == "sites":
                    continue
                lines.append(("  - " if first else "    ") + f"{k}: {flow(v)}")
                first = False
            if env.get("sites"):
                lines.append("    sites:")
                for s in env["sites"]:
                    lines.append("      - " + flow(s))
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--group", action="append", default=[])
    a = ap.parse_args()
    with open(a.file) as f:
        grown = yaml.safe_load(f)
    if not isinstance(grown, dict) or grown.get("preset") != "full":
        sys.stderr.write(f"{a.file} is not a full-preset goatbuilder.yaml (run goatbuilder grow first)\n")
        return 2
    text = "" if sys.stdin.isatty() else sys.stdin.read()
    run = yaml.safe_load(text) if text.strip() else None
    with open(a.file, "w") as f:
        f.write(write(merge(grown, run, a.group)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
