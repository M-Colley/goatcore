"""Tests for .github/commit-identity/check.py (ADR 1276)."""
import importlib.util
import re
import sys
from pathlib import Path

def A(text: str) -> str:
    """An address written as `local at domain`, so no line here holds a mailbox."""
    return text.replace(" at ", "@")


ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("commit_identity", ROOT / ".github/commit-identity/check.py")
ci = importlib.util.module_from_spec(_spec)
sys.modules["commit_identity"] = ci  # dataclasses look the module up by name
_spec.loader.exec_module(ci)

NOREPLY = A("12345678+octocat at users.noreply.github.com")
PERSONAL = A("octo.cat at mail.nonexistent")
OTHER = A("someone.else at mail.nonexistent")


def commit(**kw):
    base = dict(sha="a" * 40, author_email=NOREPLY, author_name="Octo Cat", author_login="octocat",
                committer_email=A("noreply at github.com"), committer_name="GitHub", committer_login="web-flow",
                message="fix: a thing\n")
    base.update(kw)
    return ci.Commit(**base)


# ---- the address rule


def test_noreply_and_github_own_addresses_are_acceptable():
    assert ci.is_acceptable(NOREPLY)
    assert ci.is_acceptable(A("octocat at users.noreply.github.com"))
    assert ci.is_acceptable(A("49699333+dependabot[bot] at users.noreply.github.com"))
    assert ci.is_acceptable(A("noreply at github.com"))
    assert ci.is_acceptable(A("support at github.com"))


def test_reserved_example_domains_are_acceptable():
    for a in (A("noreply at project.invalid"), A("a at example.com"), A("a at docs.example.org"), A("a at host.test"), A("a at x.example")):
        assert ci.is_acceptable(a), a


def test_every_other_mailbox_is_personal_whatever_the_provider():
    for a in (PERSONAL, A("a at gmail.com"), A("a at agency.gov"), A("a at unit.mil"), A("a at company.io"),
              A("someone at github.com"), A("a at users.noreply.github.com.evil.io"), A("a at notexample.com"),
              A("a at noreply.github.com")):
        assert not ci.is_acceptable(a), a


def test_case_and_whitespace_do_not_matter():
    assert ci.is_acceptable("  " + A("NoReply at GitHub.com") + " ")
    assert not ci.is_acceptable(" " + A("A at Gmail.COM") + " ")


def test_a_string_that_is_not_a_mailbox_is_not_a_finding():
    assert ci.is_acceptable("")
    assert ci.is_acceptable("not-an-address")
    assert ci.is_acceptable(A(" at nowhere"))


def test_allow_list_takes_whole_addresses_and_domains():
    allowed = ci.load_allowed("# placeholders\n" + A("release-bot at project.org") + "\n" + A(" at lists.project.org").strip() + "\n")
    assert ci.is_acceptable(A("Release-Bot at project.org"), allowed)
    assert ci.is_acceptable(A("dev at lists.project.org"), allowed)
    assert not ci.is_acceptable(A("person at project.org"), allowed)


def test_mask_never_shows_the_mailbox():
    m = ci.mask(A("octo.cat at mailprovider.com"))
    assert m == A("o*** at m***.com")
    assert "octo.cat" not in m and "mailprovider" not in m
    assert ci.mask("garbage") == "***"


# ---- what a commit carries, and whose it is


def test_clean_commit_has_no_finding():
    assert ci.findings_of([commit(message=f"fix: x\n\nSigned-off-by: octocat <{NOREPLY}>\n")]) == []


def test_signoff_with_personal_mailbox_belongs_to_the_author_by_login_or_name():
    by_login = ci.findings_of([commit(message=f"fix: x\n\nSigned-off-by: octocat <{PERSONAL}>\n")])
    by_name = ci.findings_of([commit(message=f"fix: x\n\nsigned-off-by: OCTO CAT <{PERSONAL}>\n")])
    assert [(f.where, f.owner) for f in by_login] == [("Signed-off-by", "octocat")]
    assert [(f.where, f.owner) for f in by_name] == [("Signed-off-by", "octocat")]


def test_author_and_committer_fields_belong_to_the_accounts_github_maps():
    c = commit(author_email=PERSONAL, committer_email=OTHER, committer_login="hubot")
    got = {(f.where, f.owner) for f in ci.findings_of([c])}
    assert got == {("author", "octocat"), ("committer", "hubot")}


def test_same_address_in_author_and_committer_is_one_finding():
    c = commit(author_email=PERSONAL, committer_email=PERSONAL, committer_login="octocat")
    assert [(f.where, f.owner) for f in ci.findings_of([c])] == [("author", "octocat")]


def test_commit_github_maps_to_no_account_has_no_owner():
    c = commit(author_email=PERSONAL, author_login=None)
    assert [(f.where, f.owner) for f in ci.findings_of([c])] == [("author", None)]


def test_trailer_matching_the_author_address_belongs_to_the_author():
    c = commit(author_email=PERSONAL, message=f"x\n\nSigned-off-by: Anything <{PERSONAL.upper()}>\n")
    assert {(f.where, f.owner) for f in ci.findings_of([c])} == {("author", "octocat"), ("Signed-off-by", "octocat")}


def test_someone_elses_trailer_has_no_owner():
    msg = f"x\n\nCo-authored-by: Someone Else <{OTHER}>\nSigned-off-by: Someone Else <{OTHER}>\n"
    got = ci.findings_of([commit(message=msg)])
    assert [(f.where, f.owner) for f in got] == [("Co-authored-by", None), ("Signed-off-by", None)]


def test_a_coauthor_line_is_never_the_authors_by_name_alone():
    got = ci.findings_of([commit(message=f"x\n\nCo-authored-by: octocat <{OTHER}>\n")])
    assert [(f.where, f.owner) for f in got] == [("Co-authored-by", None)]


def test_repeated_trailer_is_reported_once_per_commit():
    msg = f"x\n\nSigned-off-by: octocat <{PERSONAL}>\nSigned-off-by: octocat <{PERSONAL}>\n"
    assert len(ci.findings_of([commit(message=msg)])) == 1


def test_trailers_are_read_anywhere_in_the_message_and_tolerate_spacing():
    msg = f"x\n\nSigned-off-by:   octocat   <{PERSONAL}>  \n\nmore text\nCo-Authored-By: A <{OTHER}>\n"
    assert [t[0] for t in ci.trailers(msg)] == ["signed-off-by", "co-authored-by"]
    assert ci.trailers("Signed-off-by: no address here") == []


# ---- forward only


def test_a_commit_made_before_the_check_took_effect_is_not_read():
    old = commit(sha="1" * 40, committed_at="2026-01-01T00:00:00Z", message=f"x\n\nSigned-off-by: octocat <{PERSONAL}>\n")
    new = commit(sha="2" * 40, committed_at="2026-03-01T00:00:00Z", message=f"x\n\nSigned-off-by: octocat <{PERSONAL}>\n")
    got = ci.findings_of([old, new], effective_from="2026-02-01T00:00:00Z")
    assert [f.sha[0] for f in got] == ["2"]
    assert len(ci.findings_of([old, new])) == 2            # no start time: everything is read
    assert ci.in_force(commit(committed_at=""), "2026-02-01T00:00:00Z")  # no time on the commit: read it


def test_effective_from_file_is_one_time_after_comments():
    assert ci.load_effective_from("# why\n\n2026-02-01T00:00:00Z\n") == "2026-02-01T00:00:00Z"
    assert ci.load_effective_from("# only comments\n") == ""
    shipped = ci.load_effective_from((ROOT / ".github/commit-identity/effective-from.txt").read_text())
    assert len(shipped) == 20 and shipped.endswith("Z") and shipped[10] == "T"


# ---- the phrase


def test_phrase_is_the_first_non_empty_line_exactly():
    assert ci.is_phrase("/email-ok", ci.ACK)
    assert ci.is_phrase("\n  /email-ok  \nthanks", ci.ACK)
    assert not ci.is_phrase("I think /email-ok is fine", ci.ACK)
    assert not ci.is_phrase("/email-ok-maintainer", ci.ACK)
    assert not ci.is_phrase("> /email-ok", ci.ACK)
    assert not ci.is_phrase("", ci.ACK)
    assert ci.is_phrase("/email-ok-maintainer", ci.OVERRIDE)


def test_only_the_persons_own_comment_counts():
    comments = [{"user": {"login": "hubot", "type": "User"}, "body": "/email-ok"},
                {"user": {"login": "octocat", "type": "User"}, "body": "what does /email-ok do?"},
                {"user": {"login": "octocat", "type": "Bot"}, "body": "/email-ok"}]
    assert not ci.own_ack_in(comments, "octocat")
    assert ci.own_ack_in(comments, "HUBOT")
    comments.append({"user": {"login": "OctoCat", "type": "User"}, "body": "/email-ok\n"})
    assert ci.own_ack_in(comments, "octocat")


# ---- the verdict


def _f(owner, where="Signed-off-by"):
    return ci.Finding("b" * 40, where, PERSONAL, owner)


def test_no_finding_passes():
    v = ci.decide([], set(), False)
    assert v.passed and ci.status_of(v)[0] == "success"


def test_first_time_blocks():
    v = ci.decide([_f("octocat")], set(), False)
    assert not v.passed and len(v.open) == 1 and ci.status_of(v)[0] == "failure"


def test_owners_acknowledgment_clears_their_own_findings_only():
    v = ci.decide([_f("octocat"), _f("hubot")], {"octocat"}, False)
    assert not v.passed
    assert [f.owner for f in v.open] == ["hubot"] and [f.owner for f in v.cleared] == ["octocat"]
    assert ci.decide([_f("OctoCat")], {"octocat"}, False).passed


def test_nobody_acknowledges_an_address_with_no_owner():
    v = ci.decide([_f(None, "Co-authored-by")], {"octocat", "hubot"}, False)
    assert not v.passed


def test_owner_override_clears_everything_for_this_pull_request():
    v = ci.decide([_f(None), _f("hubot")], set(), True)
    assert v.passed and v.overridden and len(v.cleared) == 2


# ---- what the person is told


def test_failure_comment_masks_and_gives_both_ways():
    v = ci.decide([_f("octocat"), _f(None, "Co-authored-by")], set(), False)
    body = ci.comment_body(v, pr_author="octocat", pr_author_id=12345678, base_ref="main", guide="https://guide.example/x")
    assert body.startswith(ci.MARK)
    assert PERSONAL not in body and ci.mask(PERSONAL) in body
    assert NOREPLY in body                       # the address to switch to, worked out for them
    assert "`/email-ok`" in body and "`/email-ok-maintainer`" in body
    assert "origin/main" in body and "--reset-author" in body
    assert "https://guide.example/x" in body
    assert A(" at octocat") in body


def test_cleared_comment_says_so_and_names_no_address():
    body = ci.comment_body(ci.decide([_f("octocat")], {"octocat"}, False),
                           pr_author="octocat", pr_author_id=1, base_ref="main", guide="g")
    assert "clear" in body and "***" not in body


def test_status_description_fits_githubs_limit():
    v = ci.decide([_f("octocat")] * 40, set(), False)
    assert len(ci.status_of(v)[1]) <= 140


# ---- the index of acknowledgments (registry.py)

_rspec = importlib.util.spec_from_file_location("commit_identity_registry", ROOT / ".github/commit-identity/registry.py")
reg = importlib.util.module_from_spec(_rspec)
sys.modules["commit_identity_registry"] = reg
_rspec.loader.exec_module(reg)


def _c(login, body, n=1, kind="User", pull=True, created="2026-01-01T00:00:00Z"):
    return {"user": {"login": login, "type": kind}, "body": body, "created_at": created,
            "url": f"https://api.github.com/repos/o/r/issues/comments/{n}",
            "html_url": f"https://github.com/o/r/{'pull' if pull else 'issues'}/7#issuecomment-{n}"}


def test_registry_round_trips_and_holds_no_address():
    people = {"octocat": "https://api.github.com/repos/o/r/issues/comments/1"}
    body = reg.render("2026-01-02T00:00:00Z", people)
    assert ci.parse_registry(body) == {"scanned_until": "2026-01-02T00:00:00Z", "people": people}
    assert "@" not in body


def test_registry_parse_tolerates_anything():
    assert ci.parse_registry("") == {}
    assert ci.parse_registry("no marker") == {}
    assert ci.parse_registry(ci.REGISTRY_OPEN + " not json " + ci.REGISTRY_CLOSE) == {}
    assert ci.parse_registry(ci.REGISTRY_OPEN + " [1] " + ci.REGISTRY_CLOSE) == {}


def test_merge_lists_each_persons_first_own_phrase_on_a_pull_request():
    comments = [_c("octocat", "/email-ok", 2, created="2026-01-03T00:00:00Z"),
                _c("octocat", "/email-ok", 1, created="2026-01-02T00:00:00Z"),
                _c("hubot", "is /email-ok allowed?", 3),
                _c("robot[bot]", "/email-ok", 4, kind="Bot"),
                _c("mona", "/email-ok", 5, pull=False),
                _c("lisa", "/email-ok-maintainer", 6)]
    got = reg.merge({}, comments)
    assert got == {"octocat": "https://api.github.com/repos/o/r/issues/comments/1"}


def test_merge_keeps_an_existing_entry_whatever_the_case():
    got = reg.merge({"OctoCat": "u"}, [_c("octocat", "/email-ok", 9)])
    assert got == {"OctoCat": "u"}


def test_a_pointer_counts_only_if_the_comment_is_still_the_persons_phrase():
    assert ci.comment_is_own_ack(_c("octocat", "/email-ok"), "octocat")
    assert not ci.comment_is_own_ack(_c("octocat", "changed my mind"), "octocat")
    assert not ci.comment_is_own_ack(_c("hubot", "/email-ok"), "octocat")
    assert not ci.comment_is_own_ack(None, "octocat")


# ---- the repository baseline audit (ops/ci/audit-repo-baseline.py)

_aspec = importlib.util.spec_from_file_location("audit_repo_baseline", ROOT / "ops/ci/audit-repo-baseline.py")
audit = importlib.util.module_from_spec(_aspec)
sys.modules["audit_repo_baseline"] = audit
_aspec.loader.exec_module(audit)


def _rs(enforcement="active", workflows=(), contexts=()):
    return {"enforcement": enforcement, "target": "branch", "rules": [
        {"type": "workflows", "parameters": {"workflows": [{"path": ".github/workflows/" + w} for w in workflows]}},
        {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": c} for c in contexts]}}]}


def test_identity_is_required_only_when_the_workflow_runs_and_the_status_is_required():
    g = lambda *rs: audit.grade_identity(audit.ruleset_facts(list(rs)))
    assert g(_rs(workflows=["commit-identity.yml"], contexts=["commit-identity"])) == "required"
    assert g(_rs(workflows=["commit-identity.yml"])) == "present"
    assert g(_rs(contexts=["commit-identity"])) == "missing"
    assert g(_rs("disabled", ["commit-identity.yml"], ["commit-identity"])) == "missing"
    assert g() == "missing"
    own = {"commit-identity.yml", "ci.yml"}   # the repository's own workflow also counts as running
    assert audit.grade_identity(audit.ruleset_facts([_rs(contexts=["commit-identity"])]), own) == "required"
    assert audit.grade_identity(audit.ruleset_facts([]), own) == "present"


def test_leak_gate_grades():
    facts = audit.ruleset_facts([_rs(contexts=["leak-gate"])])
    assert audit.grade_leak({"leak-gate.yml", "ci.yml"}, facts) == "required"
    assert audit.grade_leak({"leak-gate.yml"}, audit.ruleset_facts([])) == "present"
    assert audit.grade_leak({"ci.yml"}, facts) == "missing"
    assert audit.grade_leak({"ci.yml"}, facts, public=False) == "n/a"


def test_secret_scanning_needs_push_protection_or_the_required_credential_scan():
    on, off = {"status": "enabled"}, {"status": "disabled"}
    assert audit.grade_secrets({"secret_scanning": on, "secret_scanning_push_protection": on}) == "required"
    assert audit.grade_secrets({"secret_scanning": on, "secret_scanning_push_protection": off}) == "present"
    assert audit.grade_secrets({"secret_scanning": off}) == "missing"
    assert audit.grade_secrets(None) == "missing"
    by_org = audit.ruleset_facts([_rs(workflows=["credential-scan.yml"])])
    assert audit.grade_secrets({"secret_scanning": off}, by_org) == "required"
    own = {"credential-scan.yml"}
    assert audit.grade_secrets(None, audit.ruleset_facts([_rs(contexts=["credential-scan"])]), own) == "required"
    assert audit.grade_secrets(None, audit.ruleset_facts([]), own) == "present"


def test_license_applies_to_public_repositories_and_a_fork_needs_no_notice():
    assert audit.grade_license({"LICENSE", "NOTICE", "README.md"}) == "present"
    assert audit.grade_license({"LICENSE"}) == "missing"
    assert audit.grade_license({"NOTICE"}) == "missing"
    assert audit.grade_license({"LICENSE", "LICENSES"}, fork=True) == "present"
    assert audit.grade_license(set(), public=False) == "n/a"


def test_summary_counts_only_where_a_member_applies():
    rows = [dict(name="a", visibility="public", identity="required", leak="required", secrets="required", license="present"),
            dict(name="b", visibility="private", identity="required", leak="n/a", secrets="missing", license="n/a")]
    assert audit.summary(rows).splitlines() == [
        "public (1): identity 1/1, leak 1/1, secrets 1/1, license 1/1",
        "private (1): identity 1/1, leak n/a, secrets 0/1, license n/a"]


# ---- COMMITS_BASE: a fork answers for the commits over the upstream tag it merges


def _api_commit(n, email=NOREPLY):
    return {"sha": f"{n:040x}", "author": {"login": "octocat"}, "committer": {"login": "web-flow"},
            "commit": {"author": {"email": email, "name": "Octo Cat", "date": "2026-12-08T00:00:00Z"},
                       "committer": {"email": A("noreply at github.com"), "name": "GitHub",
                                     "date": "2026-12-08T00:00:00Z"},
                       "message": f"commit {n}\n"}}


def _compare_api(total, status="ahead", personal_at=None):
    """A stand-in for api() serving compare pages of `total` commits; records the paths asked."""
    asked = []
    commits = [_api_commit(n, PERSONAL if n == personal_at else NOREPLY) for n in range(total)]

    def api(path, token, method="GET", body=None):
        asked.append(path)
        assert "/pulls/" not in path, "the pull request's commit list must not be read"
        page = int(re.search(r"[?&]page=(\d+)", path).group(1))
        return {"status": status, "total_commits": total, "merge_base_commit": {"sha": "d" * 40},
                "commits": commits[(page - 1) * 100:page * 100]}
    return api, asked


def test_commits_over_a_base_read_every_page_past_250(monkeypatch):
    api, asked = _compare_api(304, personal_at=290)
    monkeypatch.setattr(ci, "api", api)
    got = ci.read_commits_over("o/r", "b" * 40, "c" * 40, "t")
    assert len(got) == 304 and len({c.sha for c in got}) == 304
    assert len(asked) == 4 and all("/compare/" + "b" * 40 + "..." + "c" * 40 in p for p in asked)
    found = ci.findings_of(got)
    assert [f.sha for f in found] == [f"{290:040x}"]


def test_commits_over_a_base_that_is_not_an_ancestor_cannot_decide(monkeypatch):
    api, _ = _compare_api(3, status="diverged")
    monkeypatch.setattr(ci, "api", api)
    try:
        ci.read_commits_over("o/r", "b" * 40, "c" * 40, "t")
    except ci.ApiError as e:
        assert "not an ancestor" in str(e)
    else:
        raise AssertionError("a diverged base must not decide")


def test_commits_base_must_be_a_full_sha(monkeypatch):
    api, asked = _compare_api(3)
    monkeypatch.setattr(ci, "api", api)
    for bad in ("v0.85.0", "b" * 12, "../pulls/1"):
        try:
            ci.read_commits_over("o/r", bad, "c" * 40, "t")
        except ci.ApiError:
            pass
        else:
            raise AssertionError(f"{bad!r} accepted")
    assert asked == []


def test_main_reads_over_commits_base_instead_of_the_pull_request(monkeypatch, tmp_path):
    api_cmp, asked = _compare_api(260, personal_at=255)
    posted = []

    def api(path, token, method="GET", body=None):
        if path.endswith("/pulls/7"):
            return {"head": {"sha": "c" * 40}, "base": {"ref": "main"},
                    "user": {"login": "octocat", "id": 1, "type": "User"}}
        if "/compare/" in path:
            return api_cmp(path, token)
        if "/comments" in path and method == "GET":
            return []
        posted.append((method, path, body))
        return {}
    monkeypatch.setattr(ci, "api", api)
    monkeypatch.setattr(ci, "read_registry", lambda org, token: {})
    monkeypatch.setattr(ci, "acknowledged_elsewhere", lambda *a: False)
    for k, v in {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "PR_NUMBER": "7", "EVENT_NAME": "pull_request_target",
                 "COMMITS_BASE": "b" * 40, "GITHUB_STEP_SUMMARY": str(tmp_path / "s")}.items():
        monkeypatch.setenv(k, v)
    assert ci.main() == 0
    status = [b for m, p, b in posted if "/statuses/" in p]
    assert status and status[0]["state"] == "failure"
    assert len(asked) == 3


# ---- every other pull request answers for the commits over its base branch as it is now


def _pull_request(monkeypatch, tmp_path, compare, base_ref="main"):
    """Run main() on pull request 7 and return (exit code, the posted status)."""
    posted = []

    def api(path, token, method="GET", body=None):
        if path.endswith("/pulls/7"):
            # base.sha is the base GitHub recorded, old: the check must not use it.
            return {"head": {"sha": "c" * 40}, "base": {"ref": base_ref, "sha": "0" * 40},
                    "user": {"login": "octocat", "id": 1, "type": "User"}}
        if path == f"/repos/o/r/git/ref/heads/{base_ref}":
            return {"object": {"sha": "b" * 40}}
        if "/comments" in path and method == "GET":
            return []
        if method == "GET":
            assert f"/compare/{'b' * 40}...{'c' * 40}?" in path, path
            return compare(path, token)
        posted.append((path, body))
        return {}
    monkeypatch.setattr(ci, "api", api)
    monkeypatch.setattr(ci, "read_registry", lambda org, token: {})
    monkeypatch.setattr(ci, "acknowledged_elsewhere", lambda *a: False)
    monkeypatch.delenv("COMMITS_BASE", raising=False)
    for k, v in {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "PR_NUMBER": "7", "EVENT_NAME": "pull_request_target",
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "s")}.items():
        monkeypatch.setenv(k, v)
    code = ci.main()
    return code, [b["state"] for p, b in posted if "/statuses/" in p]


def test_a_branch_behind_its_base_is_read_over_the_base_branch_tip(monkeypatch, tmp_path):
    compare, _ = _compare_api(7, status="diverged")
    assert _pull_request(monkeypatch, tmp_path, compare) == (0, ["success"])


def test_the_pull_requests_own_base_branch_is_used(monkeypatch, tmp_path):
    compare, _ = _compare_api(1, status="ahead")
    assert _pull_request(monkeypatch, tmp_path, compare, base_ref="feat/stacked") == (0, ["success"])


def test_a_personal_mailbox_in_the_pull_requests_own_commit_still_fails(monkeypatch, tmp_path):
    compare, _ = _compare_api(120, status="diverged", personal_at=110)
    assert _pull_request(monkeypatch, tmp_path, compare) == (0, ["failure"])


def test_a_short_read_or_no_merge_base_cannot_decide(monkeypatch, tmp_path):
    full, _ = _compare_api(3)
    for broken in ({"total_commits": 9}, {"total_commits": None}, {"merge_base_commit": None}):
        assert _pull_request(monkeypatch, tmp_path, lambda p, t: {**full(p, t), **broken}) == (2, ["error"])
