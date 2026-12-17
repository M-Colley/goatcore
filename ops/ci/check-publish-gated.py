#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-publish-gated.py: every publishing step runs only where GOAT_PUBLISH is 'true'.

    ops/ci/check-publish-gated.py              check .github/workflows/*.yml
    ops/ci/check-publish-gated.py --self-test

Pull requests, pull request CI and the merge queue run in a private copy of this
repository; the public repository receives every merge to main and every tag
and alone publishes. Release signatures are verified against this repository's
workflow identities, so an image, release, signature or attestation made in the
copy would carry the wrong identity. The public repository sets the Actions
variable GOAT_PUBLISH to 'true'; the copy leaves it unset. Builds and tests run
in both.

A publishing step is one that:

  - uses docker/build-push-action with `push:` or an `outputs:` entry holding
    `push=` that is not the literal false;
  - uses softprops/action-gh-release, actions/attest, actions/attest-build-provenance,
    actions/attest-sbom, actions/deploy-pages or ./.github/actions/attest-image;
  - uses ./.github/actions/attest-asset-sbom without `attest: false`;
  - runs `gh release create|upload|edit|delete`, `cosign sign|sign-blob|attest|
    attest-blob|copy`, `docker push`, `docker buildx imagetools create`, or
    `oras|crane|skopeo push|copy|tag`.

It is gated when `vars.GOAT_PUBLISH == 'true'` appears in its job's `if:`, its own
`if:`, or (for build-push-action and attest-asset-sbom) the `push`/`attest`
value. An `env.NAME` in any of those counts when NAME, set at workflow or job
level, holds the gate. docs/design/ci-discipline.md, "Only the public repository
publishes", has the rule.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"

GATE = re.compile(r"""vars\.GOAT_PUBLISH\s*==\s*['"]true['"]""")
ENV_REF = re.compile(r"\benv\.([A-Za-z_][A-Za-z0-9_]*)")

ALWAYS_PUBLISHING_USES = {
    "softprops/action-gh-release",
    "actions/attest",
    "actions/attest-build-provenance",
    "actions/attest-sbom",
    "actions/deploy-pages",
    "./.github/actions/attest-image",
}

PUBLISHING_RUN = re.compile(
    r"\bgh\s+release\s+(create|upload|edit|delete)\b"
    r"|\bcosign\s+(sign|sign-blob|attest|attest-blob|copy)\b"
    r"|\bdocker\s+(image\s+)?push\b"
    r"|\bimagetools\s+create\b"
    r"|\b(oras|crane|skopeo)\s+(push|copy|cp|tag)\b"
)


def _strip_comments(script: str) -> str:
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def _is_false(value) -> bool:
    return value is False or (isinstance(value, str) and value.strip().lower() == "false")


def _gated(text, env: dict) -> bool:
    if text is None or isinstance(text, bool):
        return False
    text = str(text)
    if GATE.search(text):
        return True
    return any(GATE.search(str(env.get(name, ""))) for name in ENV_REF.findall(text))


def _publishing(step: dict) -> tuple[str, list] | None:
    """(what the step publishes, the values that may carry the gate) or None."""
    uses = str(step.get("uses", "")).split("@", 1)[0]
    with_ = step.get("with") or {}
    if uses == "docker/build-push-action":
        values = []
        if "push" in with_ and not _is_false(with_["push"]):
            values.append(with_["push"])
        for line in str(with_.get("outputs", "")).splitlines():
            for part in line.split(","):
                key, _, val = part.strip().partition("=")
                if key == "push" and not _is_false(val):
                    values.append(val)
        return ("docker/build-push-action pushes", values) if values else None
    if uses in ALWAYS_PUBLISHING_USES:
        return (f"uses {uses}", [])
    if uses == "./.github/actions/attest-asset-sbom":
        attest = with_.get("attest", "true")
        return None if _is_false(attest) else (f"uses {uses}", [attest])
    run = step.get("run")
    if isinstance(run, str):
        m = PUBLISHING_RUN.search(_strip_comments(run))
        if m:
            return (f"runs `{m.group(0)}`", [])
    return None


def problems(path: Path, doc: dict) -> list[str]:
    out = []
    wf_env = doc.get("env") or {}
    for job_id, job in (doc.get("jobs") or {}).items():
        if not isinstance(job, dict):
            continue
        env = {**wf_env, **(job.get("env") or {})}
        job_gated = _gated(job.get("if"), env)
        for i, step in enumerate(job.get("steps") or []):
            found = _publishing(step)
            if not found or job_gated:
                continue
            what, values = found
            if _gated(step.get("if"), {**env, **(step.get("env") or {})}):
                continue
            if any(_gated(v, env) for v in values):
                continue
            name = step.get("name") or step.get("uses") or f"step {i + 1}"
            out.append(f"{path.name}: job {job_id}, step '{name}': {what} without vars.GOAT_PUBLISH == 'true'")
    return out


def check(workflows: Path) -> list[str]:
    out = []
    for path in sorted(workflows.glob("*.y*ml")):
        doc = yaml.safe_load(path.read_text())
        if isinstance(doc, dict):
            out += problems(path, doc)
    return out


GATED_IF = "vars.GOAT_PUBLISH == 'true' && github.ref == 'refs/heads/main'"

CASES = [
    # (what, workflow, expected problem count)
    ("ungated gh release create", {"jobs": {"r": {"steps": [{"run": "gh release create v1"}]}}}, 1),
    ("gh release create gated on the step", {"jobs": {"r": {"steps": [{"if": GATED_IF, "run": "gh release create v1"}]}}}, 0),
    ("gh release create gated on the job", {"jobs": {"r": {"if": GATED_IF, "steps": [{"run": "gh release create v1"}]}}}, 0),
    ("gh release download publishes nothing", {"jobs": {"r": {"steps": [{"run": "gh release download v1"}]}}}, 0),
    ("a commented-out docker push", {"jobs": {"r": {"steps": [{"run": "# docker push x\necho"}]}}}, 0),
    ("ungated action-gh-release", {"jobs": {"r": {"steps": [{"uses": "softprops/action-gh-release@abc"}]}}}, 1),
    ("ungated cosign sign-blob", {"jobs": {"r": {"steps": [{"run": "cosign sign-blob --yes f"}]}}}, 1),
    ("ungated attest-build-provenance", {"jobs": {"r": {"steps": [{"uses": "actions/attest-build-provenance@abc"}]}}}, 1),
    ("ungated imagetools create", {"jobs": {"m": {"steps": [{"run": "docker buildx imagetools create -t a b"}]}}}, 1),
    ("build-push push: true ungated", {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc", "with": {"push": True}}]}}}, 1),
    ("build-push push: false", {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc", "with": {"push": False}}]}}}, 0),
    ("build-push, no push", {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc", "with": {"load": True}}]}}}, 0),
    ("build-push push expression gated",
     {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc",
                                "with": {"push": "${{ " + GATED_IF + " }}"}}]}}}, 0),
    ("build-push outputs push=true ungated",
     {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc",
                                "with": {"outputs": "type=image,name=x,push=true"}}]}}}, 1),
    ("build-push outputs push expression gated",
     {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc",
                                "with": {"outputs": "type=image,name=x,push=${{ " + GATED_IF + " }}"}}]}}}, 0),
    ("build-push outputs push=false", {"jobs": {"b": {"steps": [{"uses": "docker/build-push-action@abc",
                                                                  "with": {"outputs": "type=docker,push=false"}}]}}}, 0),
    ("attest-asset-sbom with attest: false", {"jobs": {"s": {"steps": [{"uses": "./.github/actions/attest-asset-sbom",
                                                                         "with": {"attest": "false"}}]}}}, 0),
    ("attest-asset-sbom ungated by default", {"jobs": {"s": {"steps": [{"uses": "./.github/actions/attest-asset-sbom"}]}}}, 1),
    ("gate through a workflow env value",
     {"env": {"SIGN": "${{ vars.GOAT_PUBLISH == 'true' && github.ref_type == 'tag' }}"},
      "jobs": {"s": {"steps": [{"if": "env.SIGN == 'true'", "run": "cosign sign-blob f"},
                               {"uses": "./.github/actions/attest-asset-sbom", "with": {"attest": "${{ env.SIGN }}"}}]}}}, 0),
    ("an env value without the gate",
     {"env": {"SIGN": "${{ github.ref_type == 'tag' }}"},
      "jobs": {"s": {"steps": [{"if": "env.SIGN == 'true'", "run": "cosign sign-blob f"}]}}}, 1),
    ("the gate written with a different variable", {"jobs": {"r": {"if": "vars.OTHER == 'true'",
                                                                   "steps": [{"run": "docker push x"}]}}}, 1),
]


def self_test() -> int:
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        for what, doc, want in CASES:
            path = Path(d) / "wf.yml"
            path.write_text(yaml.safe_dump(doc))
            got = len(check(Path(d)))
            if got != want:
                bad += 1
                print(f"[self-test FAIL] {what}: {got} problem(s), expected {want}")
    print(f"[self-test {'ok' if not bad else 'FAIL'}] {len(CASES)} cases")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    if sys.argv[1:]:
        print(__doc__)
        return 2
    found = check(WORKFLOWS)
    for p in found:
        print(f"::error::{p}")
    if found:
        print(f"{len(found)} publishing step(s) without the GOAT_PUBLISH gate. "
              "Add vars.GOAT_PUBLISH == 'true' to the step's or job's if: (or to a "
              "build-push-action push: value); docs/design/ci-discipline.md has the rule.")
        return 1
    print("every publishing step is gated on vars.GOAT_PUBLISH == 'true'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
