"""agent-references.yml judges a pull request's own commits, with main's scripts.

The run steps are read from the workflow and executed in order in a clone of a
throwaway origin whose main has moved on since the pull request's recorded base.

Checked:
  - a commit main gained since the recorded base is not judged, and a script
    main gained since then is there to run, even when the branch merged main;
  - a vendor reference in the pull request's own commit message or added line
    is refused;
  - a pull request onto another branch is judged over that branch;
  - a pull request with no merge base is an error.

Run: python3 -m pytest tests/test_agent_references_range.py
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/agent-references.yml"
SCRIPTS = ("check-no-agent-references.sh", "check-no-agent-references-in-commits.sh", "check-no-ai-commit-credit.sh")
SITE = "claude" + ".ai"  # in two halves: this file is scanned like any other
WHO = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "Person"), ("EMAIL", "p@example.org"))}
ENV = {**os.environ, **WHO, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, message, text="plain\n"):
    (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def origin(tmp_path):
    """main: the recorded base, then a commit that names the site, then the scripts."""
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    recorded = commit(repo, "base.txt", "the recorded base")
    git(repo, "checkout", "-q", "-b", "pr")
    commit(repo, "own.txt", "the pull request's own change")
    git(repo, "checkout", "-q", "main")
    commit(repo, "later.md", f"a commit of main that names {SITE}", f"see {SITE}/x\n")
    (repo / "ops/ci").mkdir(parents=True)
    for s in SCRIPTS:
        shutil.copy2(ROOT / "ops/ci" / s, repo / "ops/ci" / s)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main gains the scripts")
    return repo, recorded


def run_workflow(tmp_path, repo, recorded, base_ref="main", head="pr"):
    git(repo, "update-ref", "refs/pull/1/head", head)
    git(repo, "checkout", "-q", "main")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(repo), str(clone)], env=ENV, check=True)
    env_file = tmp_path / "github_env"
    env_file.write_text("")
    values = {"github.event_name": "pull_request_target", "github.event.pull_request.number": "1",
              "github.event.pull_request.base.sha": recorded, "github.event.pull_request.base.ref": base_ref,
              "github.event.before": "", "github.token": "t"}

    def fill(text):
        for k, v in values.items():
            text = text.replace("${{ " + k + " }}", v)
        assert "${{" not in text, text
        return text

    out = ""
    for step in yaml.safe_load(WORKFLOW.read_text())["jobs"]["agent-references"]["steps"]:
        if "run" not in step:
            continue
        env = {**ENV, "GITHUB_ENV": str(env_file), **{k: fill(v) for k, v in step.get("env", {}).items()},
               **dict(ln.split("=", 1) for ln in env_file.read_text().splitlines())}
        r = subprocess.run(["bash", "-e", "-c", fill(step["run"])], cwd=clone, env=env, capture_output=True, text=True)
        out += r.stdout + r.stderr
        if r.returncode:
            return r.returncode, out
    return 0, out


def test_commits_the_base_branch_gained_are_not_judged(tmp_path, origin):
    code, out = run_workflow(tmp_path, *origin)
    assert code == 0, out


def test_a_branch_that_merged_main_is_judged_on_its_own_commits(tmp_path, origin):
    repo, recorded = origin
    git(repo, "checkout", "-q", "pr")
    git(repo, "merge", "-q", "--no-edit", "main")
    code, out = run_workflow(tmp_path, repo, recorded)
    assert code == 0, out


@pytest.mark.parametrize("message, text", [(f"see https://{SITE}/x", "plain\n"), ("own", f"see https://{SITE}/x\n")],
                         ids=["message", "added line"])
def test_the_pull_requests_own_reference_is_refused(tmp_path, origin, message, text):
    repo, recorded = origin
    git(repo, "checkout", "-q", "pr")
    git(repo, "merge", "-q", "--no-edit", "main")
    commit(repo, "bad.txt", message, text)
    code, out = run_workflow(tmp_path, repo, recorded)
    assert code != 0 and f"https://{SITE}/x" in out, out


def test_a_stacked_pull_request_is_judged_over_its_own_base_branch(tmp_path, origin):
    repo, recorded = origin
    git(repo, "checkout", "-q", "-b", "feat/lower", "main")
    commit(repo, "lower.txt", f"the lower branch names {SITE}")
    git(repo, "checkout", "-q", "-b", "upper")
    commit(repo, "upper.txt", "the stacked change")
    code, out = run_workflow(tmp_path, repo, recorded, base_ref="feat/lower", head="upper")
    assert code == 0, out


def test_no_merge_base_is_an_error(tmp_path, origin):
    repo, recorded = origin
    git(repo, "checkout", "-q", "--orphan", "unrelated")
    commit(repo, "unrelated.txt", "no shared history")
    code, out = run_workflow(tmp_path, repo, recorded, head="unrelated")
    assert code != 0 and "no merge base" in out, out
