"""ops/ci/check-action-pins-reachable.py against local upstream repositories (no network).

An upstream action repository with a default branch, a tag, and a branch that is then
rebuilt (its old commit orphaned), and a fork with a commit of its own. A workflow pins
each kind of commit; only a tag's commit and a commit in the default branch's history
pass.
"""
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pins_reachable", HERE / "check-action-pins-reachable.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def run(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name):
    (repo / name).write_text(name + "\n")
    run("add", "-A", cwd=repo)
    run("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", name, cwd=repo)
    return run("rev-parse", "HEAD", cwd=repo)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    up = tmp_path / "upstream/acme/act"
    up.mkdir(parents=True)
    run("init", "-q", "-b", "main", cwd=up)
    old = commit(up, "a")                      # in main's history
    tagged = commit(up, "b")
    run("tag", "v1", cwd=up)
    head = commit(up, "c")                     # main's head
    run("checkout", "-q", "-b", "1.0", cwd=up)
    orphan = commit(up, "d")                   # only on branch 1.0 ...
    run("checkout", "-q", "main", cwd=up)
    run("branch", "-D", "1.0", cwd=up)         # ... which is rebuilt: the commit is orphaned
    fork = tmp_path / "upstream/someone/act"
    run("clone", "-q", str(up), str(fork), cwd=tmp_path)
    forked = commit(fork, "e")                 # only in the fork
    monkeypatch.setenv("ACTION_PINS_URL", "file://" + str(tmp_path / "upstream") + "/{repo}")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    return {"old": old, "tagged": tagged, "head": head, "orphan": orphan, "forked": forked, "tmp": tmp_path}


def workflow(root, shas):
    wf = root / ".github/workflows"
    wf.mkdir(parents=True, exist_ok=True)
    steps = "\n".join(f"      - uses: acme/act@{s} # x" for s in shas)
    (wf / "ci.yml").write_text(f"on: push\njobs:\n  j:\n    runs-on: ubuntu-24.04\n    steps:\n{steps}\n")


def check(root, capsys):
    rc = mod.main([str(root), "--cache", str(root / "cache.json"), "--json"])
    out = capsys.readouterr()
    return rc, json.loads(out.out[:out.out.rindex("}") + 1]), out


def test_a_tag_commit_and_default_branch_commits_pass(world, tmp_path, capsys):
    root = tmp_path / "repo"
    workflow(root, [world["tagged"], world["head"], world["old"]])
    rc, res, _ = check(root, capsys)
    assert rc == 0, res
    assert "tag v1" in res[f"acme/act@{world['tagged']}"]["how"]
    assert "head" in res[f"acme/act@{world['head']}"]["how"]
    assert res[f"acme/act@{world['old']}"]["reachable"] is True


def test_an_orphaned_branch_commit_is_refused(world, tmp_path, capsys):
    root = tmp_path / "repo"
    workflow(root, [world["orphan"]])
    rc, res, out = check(root, capsys)
    assert rc == 1 and res[f"acme/act@{world['orphan']}"]["reachable"] is False
    assert "refused: acme/act@" + world["orphan"] in out.err and ".github/workflows/ci.yml:6" in out.err


def test_a_commit_only_in_a_fork_is_refused(world, tmp_path, capsys):
    root = tmp_path / "repo"
    workflow(root, [world["forked"]])
    rc, res, _ = check(root, capsys)
    assert rc == 1 and res[f"acme/act@{world['forked']}"]["reachable"] is False


def test_a_rerun_answers_from_the_cache_with_no_git_call(world, tmp_path, capsys):
    root = tmp_path / "repo"
    workflow(root, [world["tagged"], world["orphan"]])
    check(root, capsys)
    mod.Calls.git = mod.Calls.api = 0
    rc, res, out = check(root, capsys)
    assert rc == 1 and mod.Calls.git == 0 and mod.Calls.api == 0
    assert "(cached)" in res[f"acme/act@{world['tagged']}"]["how"]


def test_an_unreachable_repository_is_unsettled_not_passed(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ACTION_PINS_URL", "file://" + str(tmp_path / "nowhere") + "/{repo}")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    root = tmp_path / "repo"
    workflow(root, ["0" * 40])
    rc, res, _ = check(root, capsys)
    assert rc == 2 and res["acme/act@" + "0" * 40]["reachable"] is None


def test_paths_and_local_actions():
    assert mod.USES.match("      - uses: github/codeql-action/init@" + "a" * 40 + " # v4").group(1) == "github/codeql-action"
    assert mod.USES.match("      - uses: ./.github/actions/x") is None


def test_the_default_cache_is_outside_the_checkout(world, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "repo"
    workflow(root, [world["tagged"]])
    assert mod.main([str(root), "--json"]) == 0
    capsys.readouterr()
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == [
        ".github", ".github/workflows", ".github/workflows/ci.yml"]
    assert (tmp_path / "home/.cache/goat-action-pins/action-pins.json").is_file()
