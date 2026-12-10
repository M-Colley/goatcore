#!/usr/bin/env python3
"""check-image-pins-arm64.py: every container image the fleet pins runs on arm64.

A digest pin names exactly one manifest. When that manifest is one platform's
image rather than the multi-platform index, every machine of the other chip
fails its pull ("no matching manifest for linux/arm64"), and nothing in the
tree says so until an arm64 core or obs machine reaches that service.

The check reads the images the tree deploys: the `fleet:` pins in
ops/pins/fleet-pins.yaml, literal `*image*:` values in role defaults and
group_vars/all, and `image:` lines (and their `${VAR:-default}` defaults) in
compose files under ops/compose and the roles. For each it asks the registry
for the pinned manifest. An index passes when it lists linux/arm64 and
linux/amd64; a single-platform manifest fails (the fleet runs both chips). A
registry that does not answer reads UNKNOWN, never a pass.

    ops/ci/check-image-pins-arm64.py            # every image; exit 1 on a FAIL, 2 on UNKNOWN only
    ops/ci/check-image-pins-arm64.py --list     # the references it would check, no network
    ops/ci/check-image-pins-arm64.py --self-test

Network: anonymous registry tokens (docker.io, ghcr.io, quay.io, cgr.dev,
public.ecr.aws). Needs PyYAML. Docker Hub limits anonymous manifest reads
per address, so run it where that limit has room.
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
GHCR_ORG = "usareur-af"
WANT = {("linux", "amd64"), ("linux", "arm64")}
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")
ACCEPT = ", ".join(INDEX_TYPES + ("application/vnd.oci.image.manifest.v1+json",
                                  "application/vnd.docker.distribution.manifest.v2+json"))
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def clean(raw):
    """One image reference from a YAML value, or None when it is not one this
    check can resolve (a jinja expression, an environment variable with no
    default, a placeholder digest, a release-file pin repo@tag@sha256)."""
    v = re.sub(r"\s+#.*$", "", raw.strip()).strip().strip("\"'")
    m = re.fullmatch(r"\$\{[A-Z0-9_]+:-([^}]*)\}", v)
    if m:
        v = m.group(1)
    v = re.sub(r"\{\{\s*ghcr_org\s*\}\}", GHCR_ORG, v)
    if not v or v in ("null", "~") or "{{" in v or "$" in v or " " in v:
        return None
    if v.count("@") > 1 or re.search(r"0{64}", v) or "example" in v:
        return None
    if not re.match(r"[a-z0-9]", v):
        return None
    return v


def refs(root=ROOT):
    """{reference: [file:line, ...]} over the sources the docstring names."""
    found = {}

    def add(raw, where):
        r = clean(raw)
        if r:
            found.setdefault(r, []).append(where)

    def scan(path, pattern):
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            m = pattern.match(line)
            if m:
                add(m.group(1), f"{path.relative_to(root)}:{n}")

    pins = root / "ops/pins/fleet-pins.yaml"
    if pins.is_file():
        # Only image components: a release file or a config digest
        # (artifact_type release, config) is not a container image.
        components = (yaml.safe_load(pins.read_text()) or {}).get("components") or {}
        for name, c in components.items():
            if isinstance(c, dict) and c.get("artifact_type") in (None, "image") and isinstance(c.get("fleet"), str):
                add(c["fleet"], f"ops/pins/fleet-pins.yaml ({name})")
    var = re.compile(r"^[a-z0-9_]*image[a-z0-9_]*:\s*(\S.*)$")
    for p in sorted(root.glob("ops/ansible/roles/*/defaults/*.yml")) + sorted(root.glob("ops/ansible/group_vars/all/*.yml")):
        scan(p, var)
    img = re.compile(r"^\s*image:\s*(\S.*)$")
    compose = (sorted(root.glob("ops/compose/**/*.yml")) + sorted(root.glob("ops/ansible/roles/*/templates/*compose*.j2"))
               + sorted(root.glob("ops/ansible/roles/*/files/*compose*.yml")))
    for p in compose:
        scan(p, img)
    return found


def split(ref):
    """(registry, repository, reference) with Docker Hub's defaults applied."""
    name, sep, digest = ref.partition("@")
    first = name.split("/", 1)[0]
    if "/" in name and ("." in first or ":" in first or first == "localhost"):
        registry, repo = name.split("/", 1)
    else:
        registry, repo = "docker.io", name
    if registry == "docker.io" and "/" not in repo:
        repo = "library/" + repo
    tag = None
    if ":" in repo.rsplit("/", 1)[-1]:
        repo, tag = repo.rsplit(":", 1)
    return registry, repo, (digest if sep else (tag or "latest"))


def token(registry, repo):
    url = {"docker.io": "https://auth.docker.io/token?service=registry.docker.io&scope=repository:{r}:pull",
           "ghcr.io": "https://ghcr.io/token?scope=repository:{r}:pull",
           "quay.io": "https://quay.io/v2/auth?service=quay.io&scope=repository:{r}:pull",
           "cgr.dev": "https://cgr.dev/token?scope=repository:{r}:pull",
           "public.ecr.aws": "https://public.ecr.aws/token/?scope=repository:{r}:pull"}.get(registry)
    if not url:
        return None
    with urllib.request.urlopen(url.format(r=repo), timeout=30) as resp:
        d = json.load(resp)
    return d.get("token") or d.get("access_token")


def fetch(registry, repo, ref, tok, accept=ACCEPT):
    host = "registry-1.docker.io" if registry == "docker.io" else registry
    req = urllib.request.Request(f"https://{host}/v2/{repo}/manifests/{ref}", headers={"Accept": accept})
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def blob(registry, repo, digest, tok):
    host = "registry-1.docker.io" if registry == "docker.io" else registry
    req = urllib.request.Request(f"https://{host}/v2/{repo}/blobs/{digest}")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def judge(manifest, config_arch=None):
    """(status, detail) for one manifest: an index must list every platform in
    WANT; a single-platform manifest fails, naming its platform."""
    if manifest.get("mediaType") in INDEX_TYPES or "manifests" in manifest:
        have = {(m.get("platform", {}).get("os"), m.get("platform", {}).get("architecture"))
                for m in manifest.get("manifests", [])}
        missing = sorted(f"{o}/{a}" for o, a in WANT - have)
        if missing:
            return "FAIL", "index lacks " + ", ".join(missing)
        return "PASS", "index lists linux/amd64 and linux/arm64"
    return "FAIL", f"single-platform manifest ({config_arch or 'platform unread'}): pin the multi-platform index"


def check(ref):
    registry, repo, r = split(ref)
    try:
        tok = token(registry, repo)
        m = fetch(registry, repo, r, tok)
        arch = None
        if "manifests" not in m and m.get("config", {}).get("digest"):
            try:
                c = blob(registry, repo, m["config"]["digest"], tok)
                arch = f"{c.get('os')}/{c.get('architecture')}"
            except (urllib.error.URLError, ValueError, OSError):
                arch = None
        return judge(m, arch)
    except urllib.error.HTTPError as e:
        return "UNKNOWN", f"{registry} answered {e.code}"
    except (urllib.error.URLError, ValueError, OSError) as e:
        return "UNKNOWN", f"{registry}: {e}"


def self_test():
    ok = True

    def expect(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print(f"{'ok  ' if good else 'FAIL'} {name}: got {got!r}, want {want!r}")

    idx = {"mediaType": INDEX_TYPES[1], "manifests": [{"platform": {"os": "linux", "architecture": "amd64"}},
                                                     {"platform": {"os": "linux", "architecture": "arm64"}}]}
    expect("index with both chips passes", judge(idx)[0], "PASS")
    amd_only = {"mediaType": INDEX_TYPES[0], "manifests": idx["manifests"][:1]}
    expect("index without arm64 fails", judge(amd_only), ("FAIL", "index lacks linux/arm64"))
    single = {"mediaType": "application/vnd.docker.distribution.manifest.v2+json", "config": {"digest": "sha256:x"}}
    expect("single-platform manifest fails", judge(single, "linux/amd64")[0], "FAIL")
    expect("hub library name", split("nginx:1.27-alpine"), ("docker.io", "library/nginx", "1.27-alpine"))
    d = "sha256:" + "a" * 64
    expect("tag and digest: the digest wins", split(f"quay.io/p/e:v1@{d}"), ("quay.io", "p/e", d))
    expect("ghcr org substituted", clean('"ghcr.io/{{ ghcr_org }}/x@' + d + '"'), f"ghcr.io/{GHCR_ORG}/x@{d}")
    # The "$" + "{" split keeps generate-envrc-example.py from reading X_IMAGE as a variable the repo reads.
    expect("compose default taken", clean("$" + "{X_IMAGE:-python:3.12-alpine@" + d + "}"), f"python:3.12-alpine@{d}")
    expect("quoted value with a comment", clean('"nginx:1.27-alpine"   # njs'), "nginx:1.27-alpine")
    expect("jinja skipped", clean("{{ grafana_image }}"), None)
    expect("null skipped", clean("null"), None)
    expect("release-file pin skipped", clean(f"USAREUR-AF/goatrope@goatrope-v0.4.2@{d}"), None)
    expect("placeholder digest skipped", clean("ghcr.io/x/y@sha256:" + "0" * 64), None)
    print("self-test: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


def main(argv):
    if "--self-test" in argv:
        return self_test()
    found = refs()
    if "--list" in argv:
        for r in sorted(found):
            print(r)
        return 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = dict(zip(sorted(found), pool.map(check, sorted(found))))
    counts = {}
    for r, (status, detail) in results.items():
        counts[status] = counts.get(status, 0) + 1
        print(f"{status:<7} {r}  {detail}  [{found[r][0]}{' +' + str(len(found[r]) - 1) if len(found[r]) > 1 else ''}]")
    print("\n" + ", ".join(f"{counts[k]} {k}" for k in ("PASS", "FAIL", "UNKNOWN") if counts.get(k)))
    if counts.get("FAIL"):
        return 1
    return 2 if counts.get("UNKNOWN") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
