"""Tests for .github/dco/check.py, the Developer Certificate of Origin check."""
import importlib.util
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("dco_check", ROOT / ".github/dco/check.py")
dco = importlib.util.module_from_spec(_spec)
sys.modules["dco_check"] = dco  # dataclasses look the module up by name
_spec.loader.exec_module(dco)

PERSON = "person@example.org"
BOT = "49699333+dependabot[bot]@users.noreply.github.com"


def commit(**kw):
    base = dict(sha="c" * 40, author_name="Contributor", author_email=PERSON, author_login="contributor",
                message="fix: fixture\n\nSigned-off-by: Contributor <person@example.org>\n",
                committed_at="2026-12-10T00:00:00Z")
    base.update(kw)
    return dco.Commit(**base)


# ---- the trailer rule


def test_matching_trailer():
    assert dco.signed_off("Contributor", PERSON, "fix: fixture\n\nSigned-off-by: Contributor <person@example.org>\n")


def test_name_or_address_is_enough():
    assert dco.signed_off("Contributor", PERSON, "fix: f\n\nSigned-off-by: C. Ontributor <person@example.org>\n")
    assert dco.signed_off("Contributor", "1+c@users.noreply.github.com",
                          "fix: f\n\nSigned-off-by: contributor <other@example.org>\n")


def test_body_mention_is_not_a_trailer():
    assert not dco.signed_off("Contributor", PERSON,
                              "fix: fixture\n\nExample: Signed-off-by: Contributor <person@example.org>\n\n"
                              "Further explanation.\n")


def test_subject_alone_is_not_a_trailer():
    assert not dco.signed_off("Contributor", PERSON, "Signed-off-by: Contributor <person@example.org>")


def test_other_author_is_rejected():
    assert not dco.signed_off("Contributor", PERSON, "fix: fixture\n\nSigned-off-by: Someone Else <other@example.org>\n")


def test_noreply_alias_does_not_prove_address_ownership():
    assert not dco.signed_off("Contributor", "123+person@users.noreply.github.com",
                              "fix: fixture\n\nSigned-off-by: person <someone@example.org>\n")


def test_trailer_block_beside_other_trailers_and_prose_follows_git():
    msg = ("fix: f\n\nbody\n\nCo-authored-by: X <x@example.org>\n"
           "Signed-off-by: Contributor <person@example.org>\n")
    assert dco.signed_off("Contributor", PERSON, msg)
    # git takes a block with a Signed-off-by when a quarter of its lines are trailers
    assert dco.signed_off("Contributor", PERSON, "fix: f\n\nnote one\nSigned-off-by: Contributor <person@example.org>\n")
    assert not dco.signed_off("Contributor", PERSON,
                              "fix: f\n\na\nb\nc\nd\nSigned-off-by: Contributor <person@example.org>\n")


# ---- which commits fail


def test_all_commits_are_checked_including_merges():
    ok, unsigned = commit(), commit(sha="d" * 40, message="Merge branch 'main'\n")
    assert dco.failing([ok, unsigned], "contributor") == [unsigned]


def test_bot_identity_on_human_pr_is_not_exempt():
    c = commit(author_name="dependabot[bot]", author_email=BOT, author_login="dependabot[bot]", message="chore: x\n")
    assert dco.failing([c], "contributor") == [c]


def test_authentic_bot_pr_exception():
    c = commit(author_name="dependabot[bot]", author_email=BOT, author_login="dependabot[bot]", message="chore: x\n")
    assert dco.failing([c], "dependabot[bot]") == []


def test_human_commit_on_bot_pr_is_not_exempt():
    c = commit(message="fix: pushed on top of a dependabot branch\n")
    assert dco.failing([c], "dependabot[bot]") == [c]


def test_looks_forward_only():
    old = commit(message="fix: old\n", committed_at="2026-12-01T00:00:00Z")
    new = commit(message="fix: new\n", committed_at="2026-12-09T00:00:00Z")
    assert dco.failing([old, new], "contributor", "2026-12-08T00:00:00Z") == [new]
    text = (ROOT / ".github/dco/effective-from.txt").read_text()
    assert dco.load_effective_from(text).endswith("Z")


# ---- failure never becomes a pass


TIP, HEAD = "b" * 40, "a" * 40


def listed(n, message="fix: x\n\nSigned-off-by: Contributor <person@example.org>\n"):
    return {"sha": f"{n:040x}", "author": {"login": "contributor"},
            "commit": {"author": {"name": "Contributor", "email": PERSON},
                       "committer": {"date": "2099-01-01T00:00:00Z"}, "message": message}}


def github(commits, total=None, base_ref="main", merge_base="d" * 40, asked=None):
    """A stand-in for api(): one pull request, its base branch's tip, and their comparison."""
    def api(path, token):
        if asked is not None:
            asked.append(path)
        if path.endswith("/pulls/1"):
            # base.sha and commits are what GitHub recorded, old: the check must use neither.
            return {"commits": 193, "user": {"login": "contributor"}, "head": {"sha": HEAD},
                    "base": {"ref": base_ref, "sha": "0" * 40}}
        if path == f"/repos/o/r/git/ref/heads/{base_ref}":
            return {"object": {"sha": TIP}}
        prefix = f"/repos/o/r/compare/{TIP}...{HEAD}?per_page=100&page="
        assert path.startswith(prefix), path
        page = int(path[len(prefix):])
        return {"status": "diverged", "total_commits": len(commits) if total is None else total,
                "merge_base_commit": {"sha": merge_base}, "commits": commits[(page - 1) * 100:page * 100]}
    return api


def run_main(monkeypatch, tmp_path, api):
    for k, v in {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "PR_NUMBER": "1",
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "s")}.items():
        monkeypatch.setenv(k, v)
    with patch.object(dco, "api", side_effect=api):
        return dco.main()


def test_only_commits_over_the_base_branch_tip_are_read(monkeypatch, tmp_path):
    asked = []
    assert run_main(monkeypatch, tmp_path, github([listed(1), listed(2)], asked=asked)) == 0
    assert not [p for p in asked if p.endswith("/commits") or "/commits?" in p], "the recorded commit list was read"


def test_the_pull_requests_own_base_branch_is_used(monkeypatch, tmp_path):
    asked = []
    assert run_main(monkeypatch, tmp_path, github([listed(1)], base_ref="feat/stacked", asked=asked)) == 0
    assert "/repos/o/r/git/ref/heads/feat/stacked" in asked


def test_every_page_is_read(monkeypatch, tmp_path):
    many = [listed(n) for n in range(204)] + [listed(204, "fix: unsigned\n")]
    assert run_main(monkeypatch, tmp_path, github(many)) == 1


def test_short_read_is_not_success(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, github([listed(1)], total=2)) == 2


def test_no_merge_base_is_not_success(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, github([listed(1)], merge_base=None)) == 2


def test_too_many_commits_is_not_success(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, github([listed(n) for n in range(251)])) == 2


def test_api_error_exits_2(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, dco.ApiError("GET x: HTTP 502")) == 2


def test_unsigned_commit_exits_1(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path, github([listed(1), listed(2, "fix: x\n")])) == 1


def test_workflow_runs_the_check_from_main_and_never_the_pull_request():
    wf = (ROOT / ".github/workflows/dco.yml").read_text()
    assert "pull_request_target" in wf
    assert "ref: main" in wf
    assert "github.event.pull_request.head" not in wf
