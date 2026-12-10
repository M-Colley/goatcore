"""ops/ci/action-pins-report.py over local repositories (no network).

Two repositories of an organization pin one action under one version comment to two
commits, one of which upstream has orphaned; the report shows the split and the
unreachable commit, in its JSON and its Markdown summary.
"""
import importlib.util
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pins_report", HERE / "action-pins-report.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def run(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(name + "\n")
    run("add", "-A", cwd=repo)
    run("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", name, cwd=repo)
    return run("rev-parse", "HEAD", cwd=repo)


def test_a_split_tag_and_an_orphaned_commit_are_reported(tmp_path, monkeypatch, capsys):
    up = tmp_path / "upstream/acme/act"
    up.mkdir(parents=True)
    run("init", "-q", "-b", "main", cwd=up)
    tagged = commit(up, "a")
    run("tag", "v1", cwd=up)
    run("checkout", "-q", "-b", "v1-branch", cwd=up)
    orphan = commit(up, "b")
    run("checkout", "-q", "main", cwd=up)
    run("branch", "-D", "v1-branch", cwd=up)
    for name, sha in (("one", tagged), ("two", orphan)):
        r = tmp_path / f"upstream/org/{name}"
        r.mkdir(parents=True)
        run("init", "-q", "-b", "main", cwd=r)
        (r / ".github/workflows").mkdir(parents=True)
        (r / ".github/workflows/ci.yml").write_text(
            f"on: push\njobs:\n  j:\n    runs-on: ubuntu-24.04\n    steps:\n      - uses: acme/act@{sha} # v1\n")
        commit(r, "README")
    base = "file://" + str(tmp_path / "upstream") + "/{repo}"
    monkeypatch.setenv("ACTION_PINS_URL", base)
    monkeypatch.setenv("REPOS_URL", base)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    out = tmp_path / "out"
    assert mod.main(["--repos", "org/one", "org/two", "--out", str(out)]) == 0
    rep = json.loads((out / "action-pins.json").read_text())
    assert rep["unreachable"] == [{"action": "acme/act", "sha": orphan, "how": rep["unreachable"][0]["how"], "repos": ["org/two"]}]
    assert rep["split"] == [{"action": "acme/act", "comment": "v1", "commits": {s: r for s, r in sorted(
        {tagged: ["org/one"], orphan: ["org/two"]}.items())}}]
    md = (out / "action-pins.md").read_text()
    assert "Action pins across 2 repositories" in md and f"`acme/act@{orphan}`: org/two" in md
    assert "`acme/act` `# v1`" in md


def test_a_repository_that_does_not_clone_is_named(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOS_URL", "file://" + str(tmp_path / "nowhere") + "/{repo}")
    out = tmp_path / "out"
    assert mod.main(["--repos", "org/missing", "--out", str(out)]) == 0
    assert json.loads((out / "action-pins.json").read_text())["not_read"] == ["org/missing"]


def test_forks_are_listed_and_archived_repositories_are_not(monkeypatch):
    page = [{"full_name": "org/app"}, {"full_name": "org/fork-of-upstream", "fork": True},
            {"full_name": "org/old", "archived": True}]

    class Answer:
        def __init__(self, body):
            self.body = body

        def read(self):
            return json.dumps(self.body).encode()

    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda req, timeout: Answer(page))
    assert mod.org_repos("org") == ["org/app", "org/fork-of-upstream"]
