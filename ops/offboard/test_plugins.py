#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The shipped offboarding plug-ins against synthetic peers: a local HTTP
server standing in for the paging service and a script standing in for the
aws command. No real service or account is reached."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import offboard_accounts  # noqa: E402


class Paging(BaseHTTPRequestHandler):
    users = {}          # id -> email
    refuse_delete = False
    seen_auth = []
    page_size = 100

    def log_message(self, *_args):
        pass

    def answer(self, code, value=None):
        body = b"" if value is None else json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        cls = type(self)
        cls.seen_auth.append(self.headers.get("Authorization"))
        if self.headers.get("Authorization") != "Token token=synthetic-key":
            return self.answer(401, {"error": {"message": "Unauthorized"}})
        query = parse_qs(urlparse(self.path).query)
        needle, offset = query["query"][0].casefold(), int(query.get("offset", ["0"])[0])
        # Like the real filter: a substring match, more than the exact login.
        rows = [{"id": uid, "email": email} for uid, email in sorted(cls.users.items())
                if needle in email.casefold() or needle.split("@")[0] in email.casefold()]
        page = rows[offset:offset + cls.page_size]
        self.answer(200, {"users": page, "more": offset + cls.page_size < len(rows)})

    def do_DELETE(self):
        cls = type(self)
        if cls.refuse_delete:
            return self.answer(400, {"error": {"message": "The user cannot be deleted",
                                               "errors": ["user is on 1 schedule"]}})
        cls.users.pop(self.path.rsplit("/", 1)[1], None)
        self.answer(204)


AWS = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
state = pathlib.Path(os.environ["FIXTURE_STATE"])
args = sys.argv[1:]
with (state / "aws.jsonl").open("a") as stream:
    stream.write(json.dumps(args) + "\n")
assert args[0] == "iam" and args[-2:] == ["--output", "json"], args
verb, user = args[1], args[args.index("--user-name") + 1]
path = state / f"iam-{user}.json"
def missing():
    print(f"An error occurred (NoSuchEntity) when calling the operation: {user} cannot be found", file=sys.stderr)
    sys.exit(254)
if os.environ.get("FIXTURE_AWS") == "denied":
    print("An error occurred (AccessDenied) when calling the operation", file=sys.stderr); sys.exit(254)
if not path.exists(): missing()
doc = json.loads(path.read_text())
if verb == "get-user": print(json.dumps({"User": {"UserName": user}}))
elif verb == "get-login-profile":
    if not doc["password"]: missing()
    print(json.dumps({"LoginProfile": {"UserName": user}}))
elif verb == "list-access-keys":
    print(json.dumps({"AccessKeyMetadata": [{"AccessKeyId": k, "Status": s} for k, s in doc["keys"].items()]}))
elif verb == "delete-login-profile":
    doc["password"] = False; path.write_text(json.dumps(doc))
elif verb == "update-access-key":
    key = args[args.index("--access-key-id") + 1]
    if os.environ.get("FIXTURE_AWS") != "sticky-key":
        doc["keys"][key] = args[args.index("--status") + 1]
    path.write_text(json.dumps(doc))
else:
    sys.exit(2)
'''


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.repo = HERE.parent.parent

    def call(self, account, verb, who, env=None):
        merged = dict(os.environ, FIXTURE_STATE=str(self.state), **(env or {}))
        old = dict(os.environ)
        os.environ.clear()
        os.environ.update(merged)
        try:
            return offboard_accounts.call(self.repo, account, verb, who)
        finally:
            os.environ.clear()
            os.environ.update(old)

    # --- pagerduty

    def paging(self, users):
        handler = type("PagingPeer", (Paging,), {"users": dict(users), "refuse_delete": False,
                                                  "seen_auth": [], "page_size": 100})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        account = {"id": "paging", "type": "pagerduty", "match": "email",
                   "credential_env": ["PAGING_TOKEN"],
                   "options": {"api": f"http://127.0.0.1:{server.server_port}"}}
        return handler, account

    KEY = {"PAGING_TOKEN": "synthetic-key"}

    def test_pagerduty_matches_the_exact_login_only(self):
        handler, account = self.paging({"P1": "person@example.test",
                                        "P2": "person@example.test.invalid",
                                        "P3": "other.person@example.test"})
        answer = self.call(account, "check", ["Person@Example.test"], self.KEY)
        self.assertEqual(answer["items"], ["user P1"])
        answer = self.call(account, "remove", ["Person@Example.test"], self.KEY)
        self.assertEqual(answer, {"held": False, "items": [], "detail": "no user with this login"})
        self.assertEqual(sorted(handler.users), ["P2", "P3"])

    def test_pagerduty_reads_every_page(self):
        users = {f"X{n:03}": f"person+{n}@example.test" for n in range(7)}
        users["P9"] = "person@example.test"
        handler, account = self.paging(users)
        handler.page_size = 3
        self.assertEqual(self.call(account, "check", ["person@example.test"], self.KEY)["items"],
                         ["user P9"])

    def test_pagerduty_nothing_held_removes_nothing(self):
        handler, account = self.paging({"P3": "other@example.test"})
        self.assertFalse(self.call(account, "remove", ["person@example.test"], self.KEY)["held"])
        self.assertEqual(sorted(handler.users), ["P3"])

    def test_pagerduty_refused_delete_fails_with_the_service_reason(self):
        handler, account = self.paging({"P1": "person@example.test"})
        handler.refuse_delete = True
        with self.assertRaisesRegex(RuntimeError, "user P1 was not deleted, HTTP 400: .*on 1 schedule"):
            self.call(account, "remove", ["person@example.test"], self.KEY)

    def test_pagerduty_refused_credential_fails_and_is_never_printed(self):
        _, account = self.paging({"P1": "person@example.test"})
        with self.assertRaisesRegex(RuntimeError, "user list returned HTTP 401") as caught:
            self.call(account, "check", ["person@example.test"], {"PAGING_TOKEN": "wrong-key"})
        self.assertNotIn("wrong-key", str(caught.exception))

    # --- aws-iam

    def iam(self, users):
        script = self.state / "aws"
        script.write_text(AWS)
        script.chmod(0o755)
        for name, doc in users.items():
            (self.state / f"iam-{name}.json").write_text(json.dumps(doc))
        return {"id": "cloud", "type": "aws-iam", "match": "declared", "credential_env": [],
                "options": {"aws_command": [str(script)]}}

    def iam_calls(self):
        return [json.loads(line)[1] for line in (self.state / "aws.jsonl").read_text().splitlines()]

    def test_aws_iam_disables_password_and_active_keys_and_keeps_the_user(self):
        account = self.iam({"synthetic-user": {"password": True,
                                               "keys": {"AKIAFIRST": "Active", "AKIAOLD": "Inactive"}}})
        answer = self.call(account, "check", ["synthetic-user"])
        self.assertEqual(answer["items"], ["IAM user synthetic-user: console password",
                                           "IAM user synthetic-user: 1 active access key(s)"])
        self.assertNotIn("delete-login-profile", self.iam_calls())
        answer = self.call(account, "remove", ["synthetic-user"])
        self.assertFalse(answer["held"])
        doc = json.loads((self.state / "iam-synthetic-user.json").read_text())
        self.assertEqual(doc, {"password": False, "keys": {"AKIAFIRST": "Inactive", "AKIAOLD": "Inactive"}})
        self.assertNotIn("delete-user", self.iam_calls())

    def test_aws_iam_unknown_user_holds_nothing(self):
        account = self.iam({})
        self.assertEqual(self.call(account, "remove", ["no-such-user"])["held"], False)
        self.assertEqual(self.iam_calls(), ["get-user", "get-user"])

    def test_aws_iam_key_that_stays_active_is_reported_held(self):
        account = self.iam({"synthetic-user": {"password": False, "keys": {"AKIAFIRST": "Active"}}})
        answer = self.call(account, "remove", ["synthetic-user"], {"FIXTURE_AWS": "sticky-key"})
        self.assertEqual(answer["items"], ["IAM user synthetic-user: 1 active access key(s)"])

    def test_aws_iam_denied_call_fails_rather_than_reading_as_absent(self):
        account = self.iam({"synthetic-user": {"password": True, "keys": {}}})
        with self.assertRaisesRegex(RuntimeError, "iam get-user failed: .*AccessDenied"):
            self.call(account, "check", ["synthetic-user"], {"FIXTURE_AWS": "denied"})


    # --- iac-map (accounts whose users are managed as code)

    USERS_TF = 'locals {\n  admin_users = {\n    "ana.example" = {\n      Name = "Ana Example"\n    }\n  }\n\n  developer_users = {}\n\n  viewer_users = {\n    "bo.example" = {\n      Name = "Bo Example"\n    }\n    "cy.example" = {\n      Name = "Cy Example"\n    }\n  }\n\n  alumni_users = {}\n}\n'

    def iac(self):
        stub_dir = self.state / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "gh"
        stub.write_text('#!/usr/bin/env python3\n# A synthetic GitHub for the iac-map plug-in: one repository whose file,\n# refs and pull requests live in FIXTURE_STATE. No network.\nimport base64, json, os, pathlib, sys\nstate = pathlib.Path(os.environ["FIXTURE_STATE"])\nargs = sys.argv[1:]\nassert args[0] == "api", args\nendpoint = args[1]\nmethod = args[args.index("--method") + 1] if "--method" in args else "GET"\nbody = json.loads(sys.stdin.read()) if "--input" in args else None\nwith (state / "gh-calls.jsonl").open("a") as stream:\n    stream.write(json.dumps([method, endpoint]) + "\\n")\nfiles = state / "files"\npulls = state / "pulls.json"\nopen_pulls = json.loads(pulls.read_text()) if pulls.exists() else []\nif endpoint.startswith("repos/org/infra/contents/"):\n    path, _, query = endpoint[len("repos/org/infra/contents/"):].partition("?")\n    ref = query.split("ref=")[1] if "ref=" in query else body.get("branch", "main") if body else "main"\n    target = files / ref / path\n    if method == "PUT":\n        target.parent.mkdir(parents=True, exist_ok=True)\n        target.write_bytes(base64.b64decode(body["content"]))\n        print(json.dumps({"content": {"sha": "new"}}))\n    else:\n        print(json.dumps({"encoding": "base64", "sha": "s1",\n                          "content": base64.b64encode(target.read_bytes()).decode()}))\nelif endpoint.startswith("repos/org/infra/pulls?"):\n    head = endpoint.split("head=org:")[1]\n    print(json.dumps([p for p in open_pulls if p["head"] == head]))\nelif endpoint == "repos/org/infra/pulls":\n    pr = {"head": body["head"], "html_url": f"https://example.test/org/infra/pull/{len(open_pulls) + 1}"}\n    open_pulls.append(pr)\n    pulls.write_text(json.dumps(open_pulls))\n    print(json.dumps(pr))\nelif endpoint == "repos/org/infra/git/ref/heads/main":\n    print(json.dumps({"object": {"sha": "base"}}))\nelif endpoint == "repos/org/infra/git/refs":\n    print(json.dumps({"ref": body["ref"]}))\nelse:\n    print("unknown endpoint " + endpoint, file=sys.stderr)\n    sys.exit(1)\n')
        stub.chmod(0o755)
        main = self.state / "files" / "main" / "users.tf"
        main.parent.mkdir(parents=True)
        main.write_text(self.USERS_TF)
        account = {"id": "cloud-users", "type": "iac-map", "match": "declared",
                    "credential_env": [],
                    "options": {"repo": "org/infra", "path": "users.tf",
                                 "from_maps": ["admin_users", "developer_users", "viewer_users"],
                                 "to_map": "alumni_users"}}
        env = {"PATH": str(stub_dir) + os.pathsep + os.environ["PATH"]}
        return account, env

    def test_iac_map_check_reads_the_entry_in_an_access_map(self):
        account, env = self.iac()
        held = self.call(account, "check", ["bo.example"], env)
        self.assertTrue(held["held"])
        self.assertEqual(held["items"], ["viewer_users.bo.example"])
        self.assertFalse(self.call(account, "check", ["no.one"], env)["held"])

    def test_iac_map_remove_proposes_the_move_and_never_reports_it_done(self):
        account, env = self.iac()
        answer = self.call(account, "remove", ["bo.example"], env)
        self.assertTrue(answer["held"])
        self.assertEqual(answer["pending"], "merge and apply https://example.test/org/infra/pull/1")
        proposed = (self.state / "files" / "offboard/bo.example" / "users.tf").read_text()
        self.assertNotIn('"bo.example"', proposed.split("alumni_users")[0])
        self.assertIn('"bo.example" = {', proposed.split("alumni_users")[1])
        self.assertIn('"cy.example"', proposed.split("alumni_users")[0])
        # The base branch, and so the live account behind it, is untouched.
        self.assertEqual((self.state / "files" / "main" / "users.tf").read_text(), self.USERS_TF)

    def test_iac_map_reuses_an_open_pull_request(self):
        account, env = self.iac()
        first = self.call(account, "remove", ["ana.example"], env)
        second = self.call(account, "remove", ["ana.example"], env)
        self.assertEqual(first["pending"], second["pending"])
        calls = (self.state / "gh-calls.jsonl").read_text()
        self.assertEqual(calls.count('["POST", "repos/org/infra/pulls"]'), 1)

    def test_iac_map_reads_gone_once_the_change_is_on_the_base_branch(self):
        account, env = self.iac()
        self.call(account, "remove", ["bo.example"], env)
        merged = (self.state / "files" / "offboard/bo.example" / "users.tf").read_text()
        (self.state / "files" / "main" / "users.tf").write_text(merged)
        self.assertFalse(self.call(account, "check", ["bo.example"], env)["held"])

    def test_iac_map_refuses_a_file_it_cannot_read_as_maps(self):
        account, env = self.iac()
        account["options"]["from_maps"] = ["missing_users"]
        with self.assertRaises(RuntimeError):
            self.call(account, "check", ["bo.example"], env)


if __name__ == "__main__":
    unittest.main()
