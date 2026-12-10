# SPDX-License-Identifier: Apache-2.0
"""ops/scripts/held-prs.py: which open pull requests wait on a person, how old, and when to ask."""
import datetime as dt
import importlib.util
import json
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "ops" / "scripts" / "held-prs.py"
_spec = importlib.util.spec_from_file_location("held_prs", SCRIPT)
held_prs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(held_prs)

NOW = dt.datetime(2026, 12, 10, 12, 0, 0, tzinfo=dt.timezone.utc)


def pr(number, body="", created="2026-12-10T06:00:00Z", runs=()):
    return {"number": number, "title": f"pull request {number}", "url": f"https://example.org/pull/{number}",
            "isDraft": False, "createdAt": created, "author": {"login": "author"}, "body": body,
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": list(runs)}}}}]}}


def adr_tree(tmp_path, number, status):
    """A repository whose origin/main holds one ADR with this Status (the checkout itself holds none)."""
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    git("init", "-q")
    adr = tmp_path / "docs" / "adr"
    adr.mkdir(parents=True, exist_ok=True)
    (adr / f"{number}-a-decision.md").write_text(
        f"# ADR {number}\n\n| Field | Value |\n|---|---|\n| Status | {status} |\n| Date | 2026-12-01 |\n",
        encoding="utf-8")
    git("add", "docs")
    git("-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", "adr")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("rm", "-q", "-r", "docs")
    return tmp_path


def test_a_pull_request_with_no_hold_is_not_listed(tmp_path):
    body = "Held on the registry, where intents carry no ports line.\nMerges after #3145, which adds ADR 1319."
    assert held_prs.collect({"o/r": [pr(1, body)]}, NOW, tmp_path) == []


def test_a_held_on_line_is_listed_with_its_age(tmp_path):
    rows = held_prs.collect({"o/r": [pr(2, "## What\n\n**Held on:** warrant widening for the partner feed\n")]},
                            NOW, tmp_path)
    assert [(r["number"], r["kind"], r["what"], r["age_hours"], r["ask"]) for r in rows] == [
        (2, "body", "warrant widening for the partner feed", 6, False)]


def test_a_hold_older_than_24_hours_is_an_ask(tmp_path):
    rows = held_prs.collect({"o/r": [pr(3, "- Held on: a person to choose the staging authority",
                                        created="2026-12-09T11:00:00Z")]}, NOW, tmp_path)
    assert rows[0]["age_hours"] == 25 and rows[0]["ask"] is True
    assert "ASK" in held_prs.render(rows, False)


def test_an_adr_hold_on_a_proposed_adr_stays_held(tmp_path):
    root = adr_tree(tmp_path, "1278", "Proposed")
    rows = held_prs.collect({"o/r": [pr(4, "Merge after ADR 1278 is accepted.", created="2026-12-01T00:00:00Z")]},
                            NOW, root)
    assert [(r["kind"], r["adr"], r["adr_status"], r["cleared"], r["ask"]) for r in rows] == [
        ("adr", "1278", "Proposed", False, True)]
    assert "decide ADR 1278 (now Proposed)" in held_prs.render(rows, False)


def test_an_adr_hold_clears_once_main_says_accepted(tmp_path):
    root = adr_tree(tmp_path, "1278", "Accepted (2026-12-10)")
    rows = held_prs.collect({"o/r": [pr(5, "Held on: ADR 1278 accepted", created="2026-12-01T00:00:00Z")]},
                            NOW, root)
    assert rows[0]["cleared"] is True and rows[0]["ask"] is False
    assert "remove the Held on line" in held_prs.render(rows, False)


def test_an_adr_named_twice_is_one_hold(tmp_path):
    body = "Held on: ADR 1278 accepted\n\nMerge after ADR 1278 is accepted."
    assert len(held_prs.collect({"o/r": [pr(6, body)]}, NOW, tmp_path)) == 1


def test_an_adr_not_on_main_is_held(tmp_path):
    rows = held_prs.collect({"o/r": [pr(7, "Held on: ADR 9999 accepted")]}, NOW, tmp_path)
    assert rows[0]["adr_status"] is None and rows[0]["cleared"] is False


def test_a_job_waiting_for_an_environment_approval_is_held_from_its_start(tmp_path):
    runs = [{"name": "release", "status": "WAITING", "startedAt": "2026-12-09T10:00:00Z"},
            {"name": "test", "status": "COMPLETED", "startedAt": "2026-12-09T10:00:00Z"}, {}]
    rows = held_prs.collect({"o/r": [pr(8, created="2026-12-01T00:00:00Z", runs=runs)]}, NOW, tmp_path)
    assert [(r["kind"], r["what"], r["age_hours"], r["ask"]) for r in rows] == [
        ("environment", "environment approval for release", 26, True)]


def test_asks_come_first_then_held_then_cleared(tmp_path):
    root = adr_tree(tmp_path, "1278", "Accepted")
    prs = [pr(10, "Held on: ADR 1278 accepted"), pr(11, "Held on: a decision"),
           pr(12, "Held on: an older decision", created="2026-12-01T00:00:00Z")]
    assert [r["number"] for r in held_prs.collect({"o/r": prs}, NOW, root)] == [12, 11, 10]


def test_cli_reads_a_saved_answer_and_prints_json(tmp_path):
    saved = tmp_path / "answer.json"
    saved.write_text(json.dumps({"o/r": [pr(20, "Held on: environment approval for deploy",
                                             created="2026-12-08T12:00:00Z")]}), encoding="utf-8")
    out = subprocess.run([sys.executable, str(SCRIPT), "--from", str(saved), "--json",
                          "--now", "2026-12-10T12:00:00Z"], capture_output=True, text=True, check=True)
    doc = json.loads(out.stdout)
    assert doc["ask_after_hours"] == 24
    assert [(h["number"], h["age_hours"], h["ask"]) for h in doc["holds"]] == [(20, 48, True)]


def test_an_adr_accepted_only_in_the_checkout_is_still_held(tmp_path):
    root = adr_tree(tmp_path, "1278", "Proposed")
    (root / "docs" / "adr").mkdir(parents=True)
    (root / "docs" / "adr" / "1278-a-decision.md").write_text("| Status | Accepted |\n", encoding="utf-8")
    rows = held_prs.collect({"o/r": [pr(30, "Held on: ADR 1278 accepted")]}, NOW, root)
    assert rows[0]["adr_status"] == "Proposed" and rows[0]["cleared"] is False


def test_a_waiting_run_past_the_first_page_of_checks_is_found():
    first = [{"name": f"job {i}", "status": "COMPLETED"} for i in range(100)]
    held = pr(31, created="2026-12-01T00:00:00Z", runs=first)
    held["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"].update(
        {"checkRunCountsByState": [{"state": "WAITING", "count": 1}, {"state": "SUCCESS", "count": 100}],
         "pageInfo": {"hasNextPage": True, "endCursor": "p1"}})
    asked = []

    def page(cursor):
        asked.append(cursor)
        return {"pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{"name": "release", "status": "WAITING", "startedAt": "2026-12-09T10:00:00Z"}]}
    held_prs.complete_contexts(held, page)
    assert asked == ["p1"]
    assert [r["what"] for r in held_prs.collect({"o/r": [held]}, NOW)] == ["environment approval for release"]


def test_no_second_read_when_the_first_page_holds_every_waiting_run():
    runs = [{"name": "release", "status": "WAITING", "startedAt": "2026-12-09T10:00:00Z"}]
    held = pr(32, runs=runs)
    held["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"].update(
        {"checkRunCountsByState": [{"state": "WAITING", "count": 1}],
         "pageInfo": {"hasNextPage": True, "endCursor": "p1"}})
    held_prs.complete_contexts(held, lambda c: (_ for _ in ()).throw(AssertionError("read again")))
