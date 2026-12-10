# SPDX-FileCopyrightText: 2026 U.S. Federal Government (in countries where recognized)
# SPDX-License-Identifier: Apache-2.0
"""ops/ci/review-verdict.py: a PASS is written only on the pull request's head, only once every
check on it is green; a FIX is written whatever the checks say; nothing is posted on a refusal."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("review_verdict", ROOT / "ops/ci/review-verdict.py")
rv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rv)

HEAD = "a" * 40
OTHER = "b" * 40


def run(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def st(context, state):
    return {"context": context, "state": state}


def test_a_pass_on_a_green_head_is_written():
    assert rv.decide(HEAD, HEAD, "PASS", [run("rust"), run("docs", conclusion="skipped")],
                     [st("leak-gate", "success")]) == (0, "ok")


@pytest.mark.parametrize("runs,statuses,named", [
    ([run("rust", conclusion="failure")], [], "rust: failure"),
    ([run("rust", status="in_progress", conclusion=None)], [], "rust: in_progress"),
    ([run("rust", status="queued", conclusion=None)], [], "rust: queued"),
    ([run("rust", conclusion="cancelled")], [], "rust: cancelled"),
    ([run("rust", conclusion="timed_out")], [], "rust: timed_out"),
    ([run("rust", conclusion="action_required")], [], "rust: action_required"),
    ([], [st("commit-identity", "pending")], "commit-identity: pending"),
    ([], [st("leak-gate", "failure")], "leak-gate: failure"),
    ([], [st("leak-gate", "error")], "leak-gate: error"),
])
def test_a_pass_is_refused_while_any_check_is_red_or_pending(runs, statuses, named):
    code, msg = rv.decide(HEAD, HEAD, "PASS", runs, statuses)
    assert code == 4 and named in msg


def test_a_fix_is_written_whatever_the_checks_say():
    assert rv.decide(HEAD, HEAD, "FIX", [run("rust", conclusion="failure")],
                     [st("leak-gate", "pending")]) == (0, "ok")


@pytest.mark.parametrize("verdict", ["PASS", "FIX"])
def test_a_verdict_on_a_head_that_moved_is_refused(verdict):
    code, msg = rv.decide(OTHER, HEAD, verdict, [], [])
    assert code == 3 and OTHER in msg and HEAD in msg


def test_only_the_newest_status_of_a_context_counts_and_its_own_is_left_out():
    # The statuses API lists newest first: a success after an earlier failure is green.
    statuses = [st("leak-gate", "success"), st("leak-gate", "failure"),
                st("review-verdict", "failure")]
    assert rv.not_green([], statuses) == []
    # ...and a failure after an earlier success is red.
    assert rv.not_green([], [st("leak-gate", "failure"), st("leak-gate", "success")]) == ["leak-gate: failure"]


def test_pages_reads_every_page():
    calls = []

    def fake(path, tok):
        calls.append(path)
        page = int(path.rsplit("page=", 1)[1])
        n = 100 if page < 3 else 7
        return {"check_runs": [run(f"c{page}-{i}") for i in range(n)]}

    assert len(rv.pages("/x/check-runs", "t", "check_runs", get=fake)) == 207
    assert len(calls) == 3


class FakeApi:
    """The GitHub endpoints main() calls, with every POST recorded."""

    def __init__(self, pr_head, runs, statuses, state="open", pr_author="author", commit_authors=("author",)):
        self.pr_head, self.runs, self.statuses, self.state = pr_head, runs, statuses, state
        self.pr_author, self.commit_authors = pr_author, list(commit_authors)
        self.posts = []

    def __call__(self, path, tok, method="GET", body=None):
        if method == "POST":
            self.posts.append((path, body))
            return {}
        if path.split("?")[0].endswith("/commits") and "/pulls/" in path:
            page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
            chunk = self.commit_authors[(page - 1) * 100:page * 100]
            return [{"author": None if a is None else {"login": a}} for a in chunk]
        if "/pulls/" in path:
            return {"state": self.state, "head": {"sha": self.pr_head}, "user": {"login": self.pr_author}}
        if "/check-runs" in path:
            return {"check_runs": self.runs}
        if "/statuses" in path:
            return self.statuses
        raise AssertionError(path)


@pytest.fixture
def reviewers(tmp_path):
    f = tmp_path / "reviewers.txt"
    f.write_text("# allowlist\nreviewer-a\nReviewer-B  # mixed case is one login\n")
    return f


@pytest.fixture
def fake(monkeypatch):
    def make(actor="reviewer-a", **kw):
        f = FakeApi(**kw)
        monkeypatch.setattr(rv, "api", f)
        monkeypatch.setenv("GITHUB_TOKEN", "t")
        monkeypatch.setenv("GITHUB_ACTOR", actor)
        return f
    return make


def write(reviewers, *extra):
    return rv.main(["write", "7", *extra, "--head", HEAD, "--repo", "o/r", "--reviewers", str(reviewers)])


def test_main_posts_success_for_a_pass_and_records_the_actor(fake, reviewers):
    f = fake(pr_head=HEAD, runs=[run("rust")], statuses=[st("leak-gate", "success")])
    assert write(reviewers, "PASS") == 0
    assert f.posts == [(f"/repos/o/r/statuses/{HEAD}",
                        {"state": "success", "context": "review-verdict", "description": "PASS by reviewer-a"})]


def test_main_posts_failure_for_a_fix(fake, reviewers):
    f = fake(pr_head=HEAD, runs=[run("rust", status="in_progress", conclusion=None)], statuses=[])
    assert write(reviewers, "FIX") == 0
    assert f.posts[0][1] == {"state": "failure", "context": "review-verdict", "description": "FIX by reviewer-a"}


@pytest.mark.parametrize("kw,code", [
    (dict(pr_head=HEAD, runs=[run("rust", conclusion="failure")], statuses=[]), 4),
    (dict(pr_head=OTHER, runs=[], statuses=[]), 3),
    (dict(pr_head=HEAD, runs=[], statuses=[], state="closed"), 3),
])
def test_main_posts_nothing_when_it_refuses(fake, reviewers, kw, code):
    f = fake(**kw)
    assert write(reviewers, "PASS") == code
    assert f.posts == []


@pytest.mark.parametrize("actor,kw,why", [
    ("someone-else", {}, "not on the reviewers allowlist"),
    ("reviewer-a", {"pr_author": "reviewer-a"}, "opened this pull request"),
    ("Reviewer-A", {"pr_author": "reviewer-a"}, "opened this pull request"),
    ("reviewer-b", {"commit_authors": ("author", "Reviewer-B")}, "wrote a commit on this head"),
    ("reviewer-a", {"commit_authors": ("author", None)}, "no GitHub author"),
])
@pytest.mark.parametrize("verdict", ["PASS", "FIX"])
def test_a_writer_who_is_not_allowed_or_wrote_the_change_is_refused(fake, reviewers, capsys, actor, kw, why, verdict):
    f = fake(actor=actor, pr_head=HEAD, runs=[], statuses=[], **kw)
    assert write(reviewers, verdict) == 5
    assert why in capsys.readouterr().err
    assert f.posts == []


def test_an_empty_allowlist_refuses_every_writer(fake, tmp_path):
    empty = tmp_path / "reviewers.txt"
    empty.write_text("# nobody yet\n")
    f = fake(pr_head=HEAD, runs=[], statuses=[])
    assert write(empty, "PASS") == 5
    assert f.posts == []


def test_a_pull_request_with_more_commits_than_the_api_lists_is_refused(fake, reviewers):
    f = fake(pr_head=HEAD, runs=[], statuses=[], commit_authors=["author"] * rv.COMMITS_CAP)
    assert write(reviewers, "PASS") == 5
    assert f.posts == []


def test_dry_run_posts_nothing(fake, reviewers):
    f = fake(pr_head=HEAD, runs=[], statuses=[])
    assert write(reviewers, "PASS", "--dry-run") == 0
    assert f.posts == []


def test_a_short_head_is_a_usage_error(fake, reviewers):
    fake(pr_head=HEAD, runs=[], statuses=[])
    assert rv.main(["write", "7", "PASS", "--head", "abc1234", "--repo", "o/r", "--reviewers", str(reviewers)]) == 2


def test_merge_group_posts_success_on_the_queue_commit(fake, monkeypatch):
    f = fake(pr_head=HEAD, runs=[], statuses=[])
    monkeypatch.setenv("MERGE_GROUP_SHA", OTHER)
    assert rv.main(["merge-group", "--repo", "o/r"]) == 0
    assert f.posts == [(f"/repos/o/r/statuses/{OTHER}",
                        {"state": "success", "context": "review-verdict",
                         "description": "decided on the pull request's head"})]


def test_the_shipped_allowlist_parses():
    assert isinstance(rv.read_reviewers(rv.REVIEWERS), set)


def test_the_verdict_job_runs_only_on_main_and_takes_no_writer_input():
    import yaml
    wf = yaml.safe_load((ROOT / ".github/workflows/review-verdict.yml").read_text())
    job = wf["jobs"]["verdict"]
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "github.event_name == 'workflow_dispatch'" in job["if"]
    on = wf.get("on", wf.get(True))
    assert set(on["workflow_dispatch"]["inputs"]) == {"pr", "verdict", "head"}
    run_line = job["steps"][-1]["run"]
    assert "--by" not in run_line and "--reviewers" not in run_line
