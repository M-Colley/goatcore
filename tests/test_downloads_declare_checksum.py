#!/usr/bin/env python3
"""Every file a role or a goatbuilder-run playbook downloads is checked against a
digest the repository declares.

The site bundle (ADR 1277, ADR 1279 decision 5; docs/design/site-bundle.md section 3
and build step 1) carries each downloaded file and trusts it only through a check
that does not depend on the bundle. So each `get_url` task under
ops/ansible/roles/*/tasks and roles/*/handlers, and in each playbook goatbuilder runs (named in
crates/goatbuilder/src, ops/scripts/goat-standup.sh or ops/goatbuilder), either

- declares its checksum: `checksum: sha256:<64 hex>`, or `sha256:{{ <var> }}` or
  `sha256:{{ <var>[<key>] }}` where <var> is declared in the role's defaults or the
  play's vars as a digest, or a mapping whose every value is one, or a mapping
  of release tags to such mappings (directly, or through one `set_fact` or vars
  entry that picks from such a variable). A mapping keyed by tag is named by an
  assert in the same file, which refuses a tag it declares no digest for; or
- is listed in VERIFIED_AFTER with the task in the same file that verifies what it
  downloaded, and that task exists; or
- is listed in RUN_TIME_DIGEST: a file the operator builds, whose digest the play
  measures on the controller before uploading it, so the repository cannot
  declare it. Its checksum is still `sha256:{{ ... }}`.

A download whose checksum comes from a file fetched from the same place is not
declared.

A shell, command or raw task that runs curl or wget is a download the checks
above cannot see, so it is refused: it becomes a get_url with a declared checksum.
Not refused: a probe (its output goes only to /dev/null, or --spider), and a
read of plain http:// URLs through no proxy that writes no file (a local service
or the instance metadata endpoint). A call with no literal URL (the URL comes
from a variable or a shell parameter) counts as a download.

A role template (roles/*/templates/**/*.j2) is a script or a configuration a
host runs later, so it cannot use get_url. A curl or wget in it that saves what
it fetches to a file is refused, unless TEMPLATE_VERIFIED names the check the
template runs on that file before using it. A probe, and a read into memory or
a pipe, pass. The download pages goat-get serves (*.html.j2) are read by people,
not run, and are not scanned.

Outside this gate: playbooks goatbuilder does not run, such as
goat-relay-tier4b.yml (a bench playbook run by hand)."""
import glob
import re
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops/scripts"))
from ansible_downloads import (ANSIBLE, RUN_TIME_DIGEST, VERIFIED_AFTER, files, load,  # noqa: E402
                               role_defaults, run_playbooks, set_facts, walk)
DIGEST = re.compile(r"[0-9a-f]{64}")
LITERAL = re.compile(r"sha256:([0-9a-f]{64})")
TEMPLATED = re.compile(r"sha256:\{\{\s*(\w+)((?:\[[^\]]+\])*)\s*\}\}")

SHELL_MODULES = ("shell", "command", "raw", "ansible.builtin.shell", "ansible.builtin.command",
                 "ansible.builtin.raw", "ansible.legacy.shell", "ansible.legacy.command")
FETCHER = re.compile(r"(?<![\w.-])(curl|wget)(?![\w.-])")
URL = re.compile(r"[a-z][a-z0-9+.-]*://[^\s'\"]+")
STDOUT_TO_NULL = re.compile(r"(?<![0-9])>\s*/dev/null")
PROXY = re.compile(r"(?:^|\s)(-x|--proxy|--preproxy)(?:[\s=]|$)")

# (template under ops/ansible, the file a curl or wget in it saves to): the check
# the template runs on that file before it uses it. Each is live data, so no
# digest can be declared for it.
TEMPLATE_VERIFIED = {
    ("roles/goat-public-mtls-crutch/templates/crutch-crl-refresh.sh.j2", "${TMP_PATH}"):
        '[ "${VERIFY}" = "verify OK" ] || refuse',
    ("roles/pubsub-state-repo/templates/pubsub-state-mirror.sh.j2", "$TARBALL"):
        'if ! tar tzf "$TARBALL" >/dev/null; then',
}

# Templates that run nothing and name curl or wget only as text, with the reason.
NOT_A_SCRIPT = {
    "roles/goat-falco/templates/goat-sigma-rules.yaml.j2":
        "Falco rules generated from Sigma; a condition names curl or wget as a process to detect",
}


PICK = re.compile(r"\{\{\s*(\w+)(?:\[[^\]]+\])?\s*\}\}")


def task_names(node, out):
    if isinstance(node, list):
        for x in node:
            task_names(x, out)
    elif isinstance(node, dict):
        if "name" in node:
            out.add(node["name"])
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            task_names(node.get(k), out)
    return out


def declared(value, depth=1):
    """A digest; a non-empty mapping of digests; or, at depth 2, a mapping of
    release tags to such mappings (empty when no tag's digests are declared: then
    every download of that kind is refused)."""
    if isinstance(value, str):
        return depth == 1 and bool(DIGEST.fullmatch(value))
    if isinstance(value, dict):
        if all(isinstance(v, str) for v in value.values()):
            return bool(value) and all(DIGEST.fullmatch(v) for v in value.values())
        return depth == 1 and all(isinstance(v, dict) and declared(v, 2) for v in value.values())
    return depth == 1 and False


def by_tag(value):
    return isinstance(value, dict) and (not value or all(isinstance(v, dict) for v in value.values()))


def asserts_naming(node, var, out):
    if isinstance(node, list):
        for x in node:
            asserts_naming(x, var, out)
    elif isinstance(node, dict):
        for m in ("assert", "ansible.builtin.assert"):
            if isinstance(node.get(m), dict) and re.search(r"\b" + var + r"\b", str(node[m].get("that"))):
                out.append(node.get("name"))
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            asserts_naming(node.get(k), var, out)
    return out


def shell_text(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        argv = spec.get("argv")
        return " ".join(map(str, argv)) if isinstance(argv, list) else str(spec.get("cmd", ""))
    return ""


def outputs(call):
    """Where a curl or wget call writes: each -o/-O/--output/--output-document
    argument ('-' is stdout). A short option cluster ending in o or O takes the
    rest of the cluster or the next word, so curl's -O (remote name) reads as a
    file too."""
    words = [w.strip("'\",[]") for w in call.split()]
    out = []
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w in ("--output", "--output-document"):
            out.append(nxt)
        elif w.startswith(("--output=", "--output-document=")):
            out.append(w.split("=", 1)[1])
        elif not w.startswith("--"):
            m = re.fullmatch(r"-[a-zA-Z]*?[oO](.*)", w)
            if m:
                out.append(m.group(1) or nxt)
    return out


def saves_file(call):
    """A curl or wget call that writes what it fetches to a file: an output other
    than /dev/null or stdout; wget writes a file unless told otherwise."""
    outs = outputs(call)
    wget = FETCHER.search(call).group(1) == "wget"
    return any(o not in ("/dev/null", "-") for o in outs) or (wget and not outs and "--spider" not in call)


def is_download(call):
    """A curl or wget call that may land remote bytes: not a probe (output only to
    /dev/null, --spider, or stdout sent to /dev/null), and not a read of plain
    http:// URLs through no proxy, written to no file (a local service or the
    instance metadata endpoint). wget writes a file unless told otherwise."""
    outs = outputs(call)
    if saves_file(call):
        return True
    if "/dev/null" in outs or "--spider" in call or STDOUT_TO_NULL.search(call):
        return False
    urls = URL.findall(call)
    return not (urls and all(u.startswith("http://") for u in urls) and not PROXY.search(call))


def calls(text):
    """Each curl or wget call in shell text, comment lines left out."""
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    joined = re.sub(r"\\\n", " ", text)
    return [seg for seg in re.split(r"\n|;|&&|\|\||\|", joined) if FETCHER.search(seg)]


def templates():
    return sorted(Path(f) for f in glob.glob(str(ANSIBLE / "roles/*/templates/**/*.j2"), recursive=True)
                  if not f.endswith(".html.j2") and str(Path(f).relative_to(ANSIBLE)) not in NOT_A_SCRIPT)


def template_saves():
    """(template under ops/ansible, the file each saving call writes to)."""
    out = []
    for f in templates():
        for c in calls(f.read_text(errors="replace")):
            if saves_file(c):
                kept = [o for o in outputs(c) if o not in ("/dev/null", "-")]
                out.append((str(f.relative_to(ANSIBLE)), kept[0] if kept else "(wget default)"))
    return out


def shell_downloads(node, out):
    """(task name, command text) for each shell, command or raw task with a curl or
    wget that is neither a probe nor a read of a literal plain http:// URL."""
    if isinstance(node, list):
        for x in node:
            shell_downloads(x, out)
    elif isinstance(node, dict):
        for m in SHELL_MODULES:
            if m in node:
                text = shell_text(node[m]) or str((node.get("args") or {}).get("cmd", ""))
                joined = re.sub(r"\\\n", " ", text)
                calls = [seg for seg in re.split(r"\n|;|&&|\|\||\|", joined) if FETCHER.search(seg)]
                remote = [c for c in calls if is_download(c)]
                if remote:
                    out.append((node.get("name", "(unnamed)"), text))
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            shell_downloads(node.get(k), out)
    return out


def downloads():
    for f in files():
        doc = load(f)
        found = []
        walk(doc, {}, found)
        yield f, doc, found


class DownloadsDeclareChecksum(unittest.TestCase):
    def test_every_download_is_checked_against_a_declared_digest(self):
        problems = []
        for f, doc, found in downloads():
            rel = str(f.relative_to(ANSIBLE))
            names = task_names(doc, set())
            for name, spec, scope in found:
                key = (rel, name)
                if key in RUN_TIME_DIGEST:
                    if not str(spec.get("checksum", "")).strip().startswith("sha256:{{"):
                        problems.append(f"{rel}: {name!r} is in RUN_TIME_DIGEST and has no sha256 checksum")
                    continue
                if key in VERIFIED_AFTER:
                    if VERIFIED_AFTER[key] not in names:
                        problems.append(f"{rel}: {name!r}: its verify task {VERIFIED_AFTER[key]!r} is not in the file")
                    continue
                ck = str(spec.get("checksum", "")).strip()
                if not ck:
                    problems.append(f"{rel}: {name!r} downloads {spec.get('url')!r} with no checksum")
                    continue
                if LITERAL.fullmatch(ck):
                    continue
                m = TEMPLATED.fullmatch(ck)
                if not m:
                    problems.append(f"{rel}: {name!r}: checksum {ck!r} is neither sha256:<digest> nor sha256:{{{{ var }}}}")
                    continue
                var = m.group(1)
                defaults, facts = role_defaults(f), set_facts(doc, {})
                value = scope.get(var, facts.get(var, defaults.get(var)))
                hop = PICK.fullmatch(value.strip()) if isinstance(value, str) else None
                if hop:
                    value = scope.get(hop.group(1), defaults.get(hop.group(1)))
                if by_tag(value) and not asserts_naming(doc, hop.group(1) if hop else var, []):
                    problems.append(f"{rel}: {name!r}: {hop.group(1) if hop else var} is keyed by release tag, and no assert in the file names it")
                if not (declared(value) or by_tag(value) and value == {}):
                    problems.append(f"{rel}: {name!r}: {var} is not declared as a digest, or a mapping of digests, in the play's vars or the role's defaults")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_shell_task_downloads(self):
        problems = []
        for f in files():
            rel = str(f.relative_to(ANSIBLE))
            for name, _text in shell_downloads(load(f), []):
                problems.append(f"{rel}: {name!r} downloads with curl or wget; "
                                "make it a get_url with a declared checksum")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_rule_tells_a_download_from_a_probe(self):
        tasks = yaml.safe_load("""
        - name: key into gpg
          ansible.builtin.shell: |
            curl -fsSL https://example.org/gpg \\
              | gpg --dearmor -o /etc/apt/keyrings/x.gpg
        - name: through a function
          ansible.builtin.shell:
            cmd: |
              base="https://example.org/r"
              fetch() { curl -fsSL -o "$1" "$2"; }
              fetch x.deb "$base/x.deb"
        - name: wget argv
          ansible.builtin.command:
            argv: [wget, -q, -O, /tmp/x, https://example.org/x]
        - name: probe
          ansible.builtin.shell: curl -s -o /dev/null -w '%{http_code}' https://example.org/health
        - name: probe, short flags
          ansible.legacy.shell: curl -fso /dev/null https://example.org/health
        - name: probe, redirected
          ansible.builtin.shell: curl -fsS https://example.org/health >/dev/null
        - name: raw download
          ansible.builtin.raw: curl -fsSL https://example.org/i.sh | sh
        - name: local
          ansible.builtin.shell: curl -fsS http://127.0.0.1:9100/metrics
        - name: metadata
          ansible.builtin.shell: TOKEN=$(curl -sX PUT http://169.254.169.254/latest/api/token)
        - name: variable base
          ansible.builtin.shell: |
            base="{{ release_base }}/{{ tag }}"
            curl -fsSL --retry 3 -o "$t/$asset" "$base/$asset"
        - name: presigned
          ansible.builtin.shell: curl -fsSL '{{ image_url }}' | gunzip | docker load
        - name: through a proxy
          ansible.builtin.shell: curl -x http://proxy:3128 -o /usr/local/bin/x "$URL"
        - name: plain http to a file
          ansible.builtin.shell: curl -o /usr/local/bin/x http://{{ mirror }}/x
        - name: wget plain http
          ansible.builtin.shell: wget http://$MIRROR/x
        - name: stderr only
          ansible.builtin.shell: curl -fsSLO https://example.org/x.tgz 2>/dev/null
        - name: wget probe
          ansible.builtin.shell: wget -qO- http://127.0.0.1:8080/health
        """)
        self.assertEqual([n for n, _t in shell_downloads(tasks, [])],
                         ["key into gpg", "through a function", "wget argv", "raw download",
                          "variable base", "presigned", "through a proxy", "plain http to a file",
                          "wget plain http", "stderr only"])

    def test_no_role_template_saves_a_fetched_file_unchecked(self):
        problems = []
        for rel, saved in template_saves():
            check = TEMPLATE_VERIFIED.get((rel, saved))
            if check is None:
                problems.append(f"{rel}: a curl or wget saves what it fetches to {saved}; "
                                "read it into memory, or check it and list the check in TEMPLATE_VERIFIED")
            elif check not in (ANSIBLE / rel).read_text():
                problems.append(f"{rel}: its check {check!r} is not in the template")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_each_template_listed_as_not_a_script_exists(self):
        for rel in NOT_A_SCRIPT:
            self.assertTrue((ANSIBLE / rel).is_file(), f"{rel} is gone; remove it from NOT_A_SCRIPT")

    def test_each_template_check_still_has_its_download(self):
        seen = set(template_saves())
        for key in TEMPLATE_VERIFIED:
            self.assertIn(key, seen, f"{key} no longer saves a fetched file; remove it from TEMPLATE_VERIFIED")

    def test_the_template_rule_tells_saving_from_reading(self):
        script = """
        # curl -o /tmp/commented https://example.org/x
        curl -sf "http://127.0.0.1:$PORT/report" -o /dev/null
        state="$(curl -fsS -m 8 "$ADMIN/@/*/router")"
        curl -fsS "$URL" | python3 -
        test: ["CMD", "wget", "-qO-", "http://127.0.0.1:8088/"]
        test: ["CMD", "wget", "-q", "--spider", "http://localhost:9000/health"]
        curl -sS -o "$TARBALL" -w '%{http_code}' "$PORTAL_URL/api"
        curl --fail --output "${TMP_PATH}" "${ENDPOINT}"
        wget -q "$MIRROR/pkg.deb"
        """
        self.assertEqual([outputs(c) for c in calls(script) if saves_file(c)],
                         [["$TARBALL"], ["${TMP_PATH}"], []])

    def test_each_listed_download_still_exists(self):
        seen = {(str(f.relative_to(ANSIBLE)), name) for f, _doc, found in downloads() for name, _s, _v in found}
        for key in list(VERIFIED_AFTER) + list(RUN_TIME_DIGEST):
            self.assertIn(key, seen, f"{key} is no longer a download here; remove it from its list")

    def test_the_playbooks_goatbuilder_runs_are_found(self):
        names = {p.name for p in run_playbooks()}
        for p in ("site-rathole-client.yml", "pubsub-state-mirror-deploy.yml"):
            self.assertIn(p, names)


if __name__ == "__main__":
    unittest.main()
