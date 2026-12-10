# SPDX-License-Identifier: Apache-2.0
"""The error catalog's files, read as one catalog (ADR 1199, as amended by ADR 1281).

The catalog is ops/errors/catalog.yaml (its schema and every entry written
before the split) plus one file per code under ops/errors/catalog.d/, named
<CODE>.yaml and holding that one entry as a mapping. A new code is a new file,
so two pull requests that add codes touch different files and do not conflict.

Every Python reader of the catalog loads it through this module; the Rust crate
crates/goat-errors embeds the same files at build time.
"""
import os
import re

import yaml

CATALOG = "ops/errors/catalog.yaml"
CATALOG_D = "ops/errors/catalog.d"
ENTRY_FILE = re.compile(r"^(.+)\.yaml$")


def entry_files(repo):
    """The per-code files, relative to the repository, in name order."""
    d = os.path.join(repo, CATALOG_D)
    if not os.path.isdir(d):
        return []
    return [f"{CATALOG_D}/{n}" for n in sorted(os.listdir(d)) if ENTRY_FILE.match(n)]


def paths(repo):
    """Every file of the catalog, relative to the repository."""
    return [CATALOG] + entry_files(repo)


def merge(base_text, entry_texts, problems=None):
    """One catalog from catalog.yaml's text and [(file name, text)] of the
    per-code files. A per-code file whose name is not its entry's code, or
    that is not one mapping, is named in `problems` (when given) and skipped."""
    data = yaml.safe_load(base_text) or {}
    entries = list(data.get("entries") or [])
    for name, text in entry_texts:
        e = yaml.safe_load(text)
        m = ENTRY_FILE.match(os.path.basename(name))
        if not isinstance(e, dict):
            if problems is not None:
                problems.append(f"{name}: holds no entry (one mapping: code, tool, title, ...)")
            continue
        if not m or str(e.get("code", "")) != m.group(1):
            if problems is not None:
                problems.append(f"{name}: the file is named for its code: {e.get('code', '')}.yaml")
            continue
        entries.append(e)
    data["entries"] = entries
    return data


def load(repo, problems=None):
    """The whole catalog of the tree at `repo`."""
    with open(os.path.join(repo, CATALOG), encoding="utf-8") as f:
        base = f.read()
    texts = []
    for rel in entry_files(repo):
        with open(os.path.join(repo, rel), encoding="utf-8") as f:
            texts.append((rel, f.read()))
    return merge(base, texts, problems)
