#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The one-role route: what ansible-preflight.sh checks before it runs
ops/ansible/one-role.yml.

one-role.yml runs one role on the hosts the command names:

    ops/scripts/ansible-preflight.sh -i <inventory> one-role.yml \\
        -e goat_one_role=<role> -e goat_one_role_hosts=<group or host>

Only a role listed in ops/ansible/one-role-roles.txt may run this way. Each line
names a role, its own play, a play that is that role and nothing more (no
pre_tasks, tasks, post_tasks or vars), so running the role alone is running its
own play on the hosts named (tests/one-role-route.bats checks every line), and
the extra vars the role takes on the route, the ones its own play documents.

    one_role.py check --repo DIR -- <ansible-playbook arguments>

    one_role.py bootstrap --repo DIR -- <ansible-playbook arguments>

is how ansible-preflight.sh starts the route, before it runs anything else. It
reads the operator's environment as NAME=VALUE records on stdin (its own
environment is PATH alone), refuses what the route never runs with (below,
and CONTROL_ENV: anything that picks the trunk or the source, or turns a check
off), and makes a fresh copy of the reviewed commit under
~/.cache/goat/one-role (copy_base): the trunk commit for a clone, fetched
unless GOAT_DEPLOY_OFFLINE=1 says the site is islanded; for an assembled tree,
the overlay's main, and the tree its own assemble.sh builds from it. Git runs
with no system or global config, no fsmonitor and no hooks (git_env), so the
operator's tree, index and git settings decide nothing about what is copied.
It prints, NUL-separated, the copy's folder, its tree, the NAME=VALUE pairs the
copy's preflight runs with (keep), and --end--; ansible-preflight.sh runs the
copy's own preflight with them from the copy's ops/ansible, and removes the
folder when it ends. The commits it copied are printed, and the deploy ledger
row records them (GOAT_DEPLOY_SOURCE_TREE).

    one_role.py copy --repo DIR

exits 0 when DIR is a copy bootstrap made and GOAT_ONE_ROLE_COPY names it;
else a GB-537 refusal. The copy's preflight runs it first.

The route is taken when any argument names one-role.yml. On it:
  - GOAT_SKIP_ANSIBLE_PREFLIGHT is refused: the route exists so that a one-role
    fix runs with every check;
  - only the options in VALUE_OPTS and FLAG_OPTS, written in full, and -v…;
    nothing that sets extra vars another way, skips or starts part way through
    the role's tasks, loads code from elsewhere, runs a program on the
    controller (SSH argument and vault file options) or connects elsewhere;
    a user, become user or key path given plainly;
  - extra vars only as -e key=value with plain values (no quotes, spaces,
    braces or backslashes, which Ansible decodes after this check), and only
    the route's two and the keys listed for the role;
  - in the environment, nothing that loads code, steers git or picks the trunk
    (EARLY_ENV, refused before any other check), no Ansible path setting (they
    come from this tree's ansible.cfg), and only the Ansible and Python settings
    named here (ANSIBLE_OK, PYTHON_OK);
  - this tree's ops/ansible/one-role.yml as the only playbook, inventories that
    are files of this tree, an ansible.cfg of this tree in force (run from
    ops/ansible), and every path in Ansible's config, inventory, roles,
    collections, module and plugin variables inside this tree (on the route,
    this tree is the copy bootstrap made);
  - hosts that are plain group or host names the named inventories have
    (ansible-inventory --list), never `all`, localhost, a pattern, a range or
    an exclusion.

The play name is matched without regard to case, since macOS file systems
open One-Role.yml as one-role.yml; any spelling but one-role.yml is then refused.

    one_role.py env --repo DIR
    one_role.py keep --copy DIR        (the environment as records on stdin)

print, NUL-separated, the NAME=VALUE pairs of the environment that the copy's
preflight and ansible-playbook run with on the route (env -i, keep): a fixed
base (KEEP_BASE, LC_*), secret-store settings and secret references, the
route's own settings, the names the copy's Ansible files for the listed roles
read (tree_env_names), and the GOAT_* names the copy's route scripts read
(route_goat_names). Nothing else of the operator's environment reaches the run.

What the route trusts, unchanged by these checks: the operator's
ansible-preflight.sh and this file, which make the copy (nothing else of the
operator's tree runs); the git, env, Python and Ansible on PATH and the
collections installed for them (~/.ansible/collections); the operator's SSH
configuration and agent (~/.ssh/config, SSH_AUTH_SOCK, ControlMaster sockets);
HOME, and the git config in it for the copy's own git commands; for an
assembled tree, the overlay checkout the marker names (its main is what is
copied) and that main's assemble.sh; and, on an offline run
(GOAT_DEPLOY_OFFLINE=1), the checkout's own trunk ref. The commits copied are
printed and recorded, so a wrong ref shows.

Exit 0 with nothing on stdout when the play is not one-role.yml; exit 0 printing
`one-role`, then NAME=VALUE lines for ansible-preflight.sh to export (route_env:
Ansible's module and plugin paths pinned to this tree, facts cached in memory
only, Python bytecode read from a fresh empty folder only), when the route's
checks pass (in the copy, ansible-preflight.sh then runs fresh-source.sh
offline against the commit copied); exit 1 with a GB-537 refusal on stderr
otherwise; exit 2 on a usage error. Standard library only.
"""
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

CODE = "GB-537"
PLAY = "one-role.yml"
LIST = "ops/ansible/one-role-roles.txt"
ROUTE_VARS = ("goat_one_role", "goat_one_role_hosts")
# The ansible-playbook options a route command may carry, exactly as written here
# (no attached short values, no abbreviations, -v repeated): nothing that sets
# extra vars another way, skips or starts part way through the role's tasks, or
# loads modules, plugins or a connection from elsewhere. Not the SSH argument
# options (a ProxyCommand runs on the controller; -o HostName connects to a host
# other than the one named) nor a vault password file or id (an executable one
# runs). The operator's own SSH configuration (~/.ssh/config) still applies: it
# is trusted transport, as for every play.
VALUE_OPTS = {"-i", "--inventory", "-e", "--extra-vars", "-l", "--limit", "-u", "--user", "-f", "--forks",
              "-T", "--timeout", "--private-key", "--key-file", "--become-user"}
# Option values passed on to SSH or become: plain, so they stay one argument.
PLAIN_VALUE = {"-u": r"[A-Za-z0-9_][A-Za-z0-9_.-]*", "--user": r"[A-Za-z0-9_][A-Za-z0-9_.-]*",
               "--become-user": r"[A-Za-z0-9_][A-Za-z0-9_.-]*", "-f": r"[0-9]+", "--forks": r"[0-9]+",
               "-T": r"[0-9]+", "--timeout": r"[0-9]+", "--private-key": r"[^\s'\"\\$]+", "--key-file": r"[^\s'\"\\$]+"}
FLAG_OPTS = {"-b", "--become", "-C", "--check", "-D", "--diff", "-K", "--ask-become-pass", "-k", "--ask-pass",
             "-J", "--ask-vault-pass", "--ask-vault-password", "--list-hosts", "--list-tasks", "--list-tags",
             "--syntax-check", "--verbose", "--flush-cache", "--force-handlers"}
VERBOSE = re.compile(r"-v+")
# Environment that points Ansible at a config, inventory, roles, collections,
# modules or plugins: refused on the route, which takes them from this tree's
# ansible.cfg (a path inside the tree could still be a git-ignored folder).
PATH_ENV = {"ANSIBLE_HOME", "ANSIBLE_CONFIG", "ANSIBLE_INVENTORY", "ANSIBLE_ROLES_PATH", "ANSIBLE_COLLECTIONS_PATH",
            "ANSIBLE_COLLECTIONS_PATHS", "ANSIBLE_LIBRARY", "ANSIBLE_MODULE_UTILS", "ANSIBLE_PLAYBOOK_DIR"}
PLUGIN_ENV = re.compile(r"ANSIBLE_[A-Z_]*PLUGINS")
# Where Ansible looks for modules and plugins by default includes the operator's
# home (~/.ansible/plugins/...), where a file could replace a module a listed role
# calls by its short name. On the route each of these is pinned to this tree: the
# value the environment (checked above) or ansible.cfg gives it, else
# ops/ansible/<the ansible.cfg key>.
PINNED = {"ANSIBLE_LIBRARY": "library", "ANSIBLE_MODULE_UTILS": "module_utils"}
PINNED.update({f"ANSIBLE_{t.upper()}_PLUGINS": f"{t}_plugins" for t in (
    "action", "become", "cache", "callback", "cliconf", "connection", "doc_fragment", "filter", "httpapi",
    "inventory", "lookup", "netconf", "strategy", "terminal", "test", "vars")})
# Environment that selects or skips tasks: the role would run half-done.
TAG_ENV = ("ANSIBLE_RUN_TAGS", "ANSIBLE_SKIP_TAGS")
# The only other ANSIBLE_* and PYTHON* variables the route runs with. Every other
# Ansible setting from the environment can pick the interpreter, connection, SSH
# arguments, become program, strategy, debugger, callbacks, vars plugins or fact
# cache, and every other Python one can load code into ansible-playbook.
ANSIBLE_OK = {"ANSIBLE_NOCOLOR", "ANSIBLE_FORCE_COLOR"}
PYTHON_OK = {"PYTHONUNBUFFERED", "PYTHONIOENCODING", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"}
# Environment refused before any other check: the dynamic loader's (loads code into
# every program the route starts), git's (could point the reviewed-source check
# at another tree), and the switches that pick the trunk the source is judged by.
EARLY_ENV = re.compile(r"(LD_|DYLD_|GIT_).*|GOAT_ANSIBLE_TRUNK_REMOTE|GOAT_FRESH_SOURCE_TRUNK")
# Environment that picks the trunk or the source the route copies, or turns a
# check off: refused by bootstrap, so the operator's environment never changes
# what is judged or skips a judgement. GOAT_ONE_ROLE_COPY and
# GOAT_DEPLOY_SOURCE_TREE are the route's own: set from outside, they would name
# another tree or record another source.
CONTROL_ENV = re.compile(r"GOAT_SKIP_.*|GOAT_LADDER_.*|GOAT_DEPLOY_LADDER_SKIP|GOAT_ALLOW_MASTER_GIT_MUTATE|"
                         r"GOAT_ANSIBLE_TRUNK_REMOTE|GOAT_FRESH_SOURCE_TRUNK|GOAT_OVERLAY_.*|GOAT_GOATSTUFF_DIR|"
                         r"GOAT_GOATRODEO_DIR|GOAT_ONE_ROLE_COPY|GOAT_DEPLOY_SOURCE_TREE|GOAT_PARITY_TTL_MIN")
# Secret-store client settings, kept on the route.
STORE_ENV = re.compile(r"(?:OP|BAO|VAULT|SOPS|BW)_.*|GOAT_SECRETS?_.*|GOAT_REFS_DIR|GOAT_REFERENCES_ONLY")
REF_SCHEMES = ("op://", "bao://", "bw://")
# Set by the route itself, kept from the copy's preflight to ansible-playbook;
# and the namespace and credentials of the preflight's image check.
ROUTE_SET = {"GOAT_DEPLOY_SOURCE_TREE", "GOAT_DEPLOY_LADDER_SKIP", "GOAT_ONE_ROLE_COPY",
             "GHCR_ORG", "GHCR_READ_TOKEN", "GOAT_REGISTRY_READ_TOKEN", "GHCR_TOKEN", "MIRROR_GHCR_TOKEN"}
# The copy's scripts the route runs; the GOAT_* names they read are kept.
ROUTE_SCRIPTS = ("ops/scripts/ansible-preflight.sh", "ops/scripts/with-secrets", "ops/scripts/fresh-source.sh",
                 "ops/scripts/project-setting.sh", "ops/scripts/lib/", "ops/secrets/", "ops/release/ladder_gate.py")
GOAT_NAME = re.compile(r"\bGOAT_[A-Z0-9_]*[A-Z0-9]\b")
# Role names a role pulls in: meta dependencies and include_role / import_role.
ROLE_DEP = re.compile(r"""(?:role|name)\s*[:=]\s*['"]?([a-z0-9][a-z0-9_.-]*)|^\s*-\s*['"]?([a-z0-9][a-z0-9_.-]*)['"]?\s*$""", re.M)
# ansible-playbook's environment on the route (env -i): these, LC_*, the
# secret-store settings and references, the route's own settings, and the names
# the copy reads (tree_env_names, route_goat_names).
KEEP_BASE = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TERM", "COLORTERM", "COLUMNS", "LINES",
             "TZ", "TMPDIR", "SSH_AUTH_SOCK", "OBJC_DISABLE_INITIALIZE_FORK_SAFETY",
             "http_proxy", "https_proxy", "no_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"}
ENV_LOOKUP = re.compile(r"""lookup\(\s*['"](?:ansible\.builtin\.)?env['"]\s*,\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]""")
ENV_CONFIGURED = re.compile(r"""^\s*-?\s*[a-z0-9_]*envvar[a-z0-9_]*\s*:\s*['"]?([A-Z_][A-Z0-9_]*)['"]?\s*(?:#.*)?$""", re.M)
ENV_ENVIRON = re.compile(r"""environ(?:\.get)?\s*[\[(]\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]""")
# Hosts the route never runs on: Ansible's implicit controller host.
LOCAL = {"localhost", "localhost.localdomain", "127.0.0.1"}
ROLE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Plain group or host names, joined by ":" or ",": no pattern, range, exclusion or intersection.
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
HOSTS = re.compile(rf"{NAME}(?:[:,]{NAME})*")
# One -e value on the route: key=value pairs, each value without quotes, spaces,
# braces or backslashes. Ansible decodes \xNN, \uNNNN and \n in a key=value
# value after splitting it, so a backslash would bring back what is refused here.
VAR_LIST = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=[^\s'\"{}\[\]\\]*(?:\s+[A-Za-z_][A-Za-z0-9_]*=[^\s'\"{}\[\]\\]*)*")


def listed(repo):
    """{role: (its own play, the extra vars it takes)} from the list; None when the list is missing."""
    try:
        with open(os.path.join(repo, LIST)) as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return None
    out = {}
    for line in lines:
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            out[parts[0]] = (parts[1], set(parts[2:]))
    return out


def refuse(what, fixes):
    print(f"ansible-preflight: {CODE} REFUSE — {what}; nothing was run.", file=sys.stderr)
    for f in fixes:
        print(f"  {f}", file=sys.stderr)
    sys.exit(1)


def inside(repo, path):
    real = os.path.realpath(os.path.expanduser(path))
    return real == repo or real.startswith(repo + os.sep)


def git_env(env=None, fetch=False):
    """Git's environment on the route: no system or global config and no replace refs, so
    nothing outside the repository steers it; HOME, the SSH agent and proxies only to fetch."""
    env = os.environ if env is None else env
    out = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"}
    if fetch:
        out.update({k: v for k, v in env.items() if k in ("HOME", "SSH_AUTH_SOCK") or k.lower().endswith("_proxy")})
    return out


def git(repo, *args, env=None, fetch=False):
    """(returncode, stdout) of git in repo, with git_env and no fsmonitor, hooks or external ssh command."""
    cmd = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.sshCommand=ssh",
           "-c", "protocol.file.allow=always", "-C", repo, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=git_env(env, fetch), timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return r.returncode, (r.stdout.strip() if r.returncode == 0 else (r.stderr.strip().splitlines() or [""])[-1])


def ignored(repo, path):
    """Whether git ignores the path in this tree (a local file no commit records)."""
    return git(repo, "check-ignore", "-q", "--", os.path.realpath(path))[0] == 0


def copy_base(home):
    """~/.cache/goat/one-role: the user's own folder (0700, not a link) for the route's copies."""
    if not home or not os.path.isabs(home):
        refuse(f"HOME is not set, so {PLAY} has no folder of the user's own to copy the reviewed commit into",
               ["run from a login shell with HOME set"])
    base = os.path.join(home, ".cache", "goat", "one-role")
    os.makedirs(base, mode=0o700, exist_ok=True)
    st = os.lstat(base)
    if os.path.islink(base) or st.st_uid != os.getuid():
        refuse(f"{base} is a link or not the user's own, so {PLAY} does not copy into it", [f"remove {base} and re-run"])
    os.chmod(base, 0o700)
    return os.path.realpath(base)


def copy_folder(repo):
    """The route folder of a copy that bootstrap made (its tree is DIR), or None."""
    real = os.path.realpath(repo)
    folder = os.path.dirname(real)
    named = os.environ.get("GOAT_ONE_ROLE_COPY", "")
    try:
        base = os.path.join(os.path.realpath(os.environ.get("HOME", "/nonexistent")), ".cache", "goat", "one-role")
        ok = (named and os.path.realpath(named) == real and os.path.basename(real) == "tree"
              and os.path.dirname(folder) == os.path.realpath(base) and os.path.isfile(os.path.join(folder, "route"))
              and os.lstat(folder).st_uid == os.getuid())
    except OSError:
        ok = False
    return folder if ok else None


def pyc_dir():
    """Where Python reads and writes bytecode on the route: the copy's own pyc folder, else a fresh
    one in the user's route folder. Nothing else is created or removed."""
    folder = copy_folder(os.environ.get("GOAT_ONE_ROLE_COPY", "") or "/nonexistent/x")
    if folder:
        d = os.path.join(folder, "pyc")
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d
    return tempfile.mkdtemp(prefix="pyc.", dir=copy_base(os.environ.get("HOME", "")))


def on_route(args):
    """Whether any argument that is not an option names one-role.yml, wherever it sits."""
    return any(os.path.basename(a).lower() == PLAY for a in args if not a.startswith("-"))


def parse(args, usage):
    """(playbooks, extra vars, inventories) of a route command; refuses what the route does not take."""
    books, ev, invs = [], {}, []
    plain = f"on {PLAY}, give every extra var as -e key=value, one plain value each, so the values judged are the ones the play gets"
    i = 0
    while i < len(args):
        a = args[i]
        if not a.startswith("-") or a == "-":
            books.append(a)
            i += 1
            continue
        opt, val = a, None
        if a.startswith("--") and "=" in a:
            opt, val = a.split("=", 1)
        if opt in VALUE_OPTS:
            if val is None:
                if i + 1 >= len(args):
                    refuse(f"{opt} needs a value", [usage])
                val = args[i + 1]
                i += 1
            if opt in ("-e", "--extra-vars"):
                if not VAR_LIST.fullmatch(val):
                    refuse(f"the extra vars {val!r} are not plain key=value pairs", [plain, usage])
                for tok in val.split():
                    k, v = tok.split("=", 1)
                    ev[k] = v
            elif opt in ("-i", "--inventory"):
                invs.append(val)
            elif opt in PLAIN_VALUE and not re.fullmatch(PLAIN_VALUE[opt], val):
                refuse(f"{opt} {val!r} is not a plain value", [f"give {opt} a plain name, number or path", usage])
        elif val is not None or not (opt in FLAG_OPTS or VERBOSE.fullmatch(opt)):
            refuse(f"{a!r} is not an option {PLAY} takes: it could set extra vars another way, skip or start part way "
                   "through the role's tasks, or load code from elsewhere",
                   [plain, "options it takes: " + " ".join(sorted(VALUE_OPTS | FLAG_OPTS)) + " -v…", usage])
        i += 1
    return books, ev, invs


def same_tree(repo, books, invs, usage):
    """The play, the working folder, the inventories, the config and Ansible's search paths are this tree's.
    Ansible reads the play's own folder (playbook_dir: roles, the list, group_vars) and the working
    folder (ansible.cfg and the relative paths in it) as given, not as resolved, so both must be
    ops/ansible itself, not a link to it."""
    here = os.path.realpath(os.path.join(repo, "ops/ansible"))
    if os.path.realpath(os.getcwd()) != here:
        refuse(f"the route runs from this tree's ops/ansible, not from {os.getcwd()}",
               ["cd ops/ansible && ../scripts/ansible-preflight.sh …", usage])
    for b in books:
        if b not in (PLAY, "./" + PLAY):
            refuse(f"the play is given as {b}; on the route it is {PLAY}, run from ops/ansible", [usage])
    if not os.path.isfile(PLAY) or os.path.islink(PLAY):
        refuse(f"ops/ansible/{PLAY} is missing or a link in this tree", [usage])
    if not invs:
        refuse(f"{PLAY} needs the inventory named with -i: the default one in ansible.cfg is a local file no commit records",
               ["give -i inventory/<file> for each inventory the run needs", usage])
    for inv in invs:
        if not os.path.isfile(inv) or not inside(repo, inv) or ignored(repo, inv):
            refuse(f"the inventory {inv} is not a file this tree's commits record (missing, a folder, outside the tree, or ignored by git)",
                   ["give the inventory files under ops/ansible/inventory that the tree carries", usage])
    env_checks(os.environ)
    cfg = os.environ.get("ANSIBLE_CONFIG") or "ansible.cfg"
    if not os.path.isfile(cfg) or not inside(repo, cfg):
        refuse(f"no ansible.cfg of this tree is in force (ANSIBLE_CONFIG unset and none in {os.getcwd()}), so Ansible would "
               "read a config from outside it", ["run from ops/ansible: cd ops/ansible && ../scripts/ansible-preflight.sh …", usage])


def early_checks(env):
    """Refuses what loads code, steers git or picks the trunk (EARLY_ENV), before any other check."""
    for name in sorted(env):
        if EARLY_ENV.fullmatch(name):
            refuse(f"{name} is set; on {PLAY} nothing in the environment may load code into the run, point git at another "
                   "tree, or pick the trunk the source is judged by", [f"unset {name} and re-run"])


def env_checks(env):
    """Refuses Ansible and Python settings other than the display and bytecode ones, and the tag switches."""
    for name in TAG_ENV:
        if env.get(name):
            refuse(f"{name} is set, which would run only part of the role", [f"unset {name} and re-run"])
    for name, value in sorted(env.items()):
        if name in PATH_ENV or PLUGIN_ENV.fullmatch(name):
            refuse(f"{name} is set; on {PLAY} Ansible's config, inventory, roles, collections, module and plugin paths come "
                   "from this tree's ansible.cfg only, so nothing outside review is read",
                   [f"unset {name} and re-run from ops/ansible"])
        elif (name.startswith("PYTHON") and name not in PYTHON_OK) or (name.startswith("ANSIBLE_") and name not in ANSIBLE_OK):
            refuse(f"{name} is set; on {PLAY} the environment carries no Ansible or Python setting but the display "
                   "ones and this tree's paths, so nothing outside the tree changes what runs, where or how",
                   [f"unset {name} and re-run; settings the role needs are in this tree's ansible.cfg, inventory and group_vars"])


def pinned_paths(here):
    """NAME=VALUE lines pinning Ansible's module and plugin paths to this tree (PINNED)."""
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    cfg.read(os.path.join(here, "ansible.cfg"))
    out = []
    for name, key in sorted(PINNED.items()):
        value = cfg.get("defaults", key, fallback="") or key
        parts = [os.path.realpath(os.path.join(here, os.path.expanduser(p.strip())))
                 for p in re.split(r"[:,]", value) if p.strip()]
        out.append(f"{name}={os.pathsep.join(parts)}")
    return out


def route_env(here, pycache):
    """NAME=VALUE lines ansible-preflight.sh exports on the route: Ansible's module and plugin
    paths pinned to this tree; facts cached in memory only (ansible.cfg's jsonfile cache sits in
    the operator's home, and a cached key becomes a host var above role defaults and group_vars);
    Python bytecode read and written only in a fresh empty folder (a planted __pycache__ file
    beside an unchanged plugin source would otherwise run in its place)."""
    return pinned_paths(here) + ["ANSIBLE_CACHE_PLUGIN=memory", f"PYTHONPYCACHEPREFIX={pycache}", "PYTHONDONTWRITEBYTECODE=1"]


def inventory_hosts(invs, here, usage, pycache):
    """{group or host name: the hosts it reaches} for the named inventories, read by
    ansible-inventory --list with the route's own environment. A group reaches the hosts of
    its child groups; --list names an empty group only among its parent's children."""
    cmd = ["ansible-inventory"]
    for inv in invs:
        cmd += ["-i", inv]
    cmd.append("--list")
    env = dict(os.environ)
    env.update(line.split("=", 1) for line in route_env(here, pycache))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        refuse(f"the hosts could not be checked against the inventory: {' '.join(cmd)} did not run ({e})", [usage])
    try:
        data = json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        refuse(f"the hosts could not be checked against the inventory: {' '.join(cmd)} exited {r.returncode}",
               [(r.stderr.strip().splitlines() or [""])[-1], usage])
    groups = {g: spec for g, spec in data.items() if g != "_meta" and isinstance(spec, dict)}
    for spec in list(groups.values()):
        for child in spec.get("children") or []:
            groups.setdefault(child, {})
    hosts = set(((data.get("_meta") or {}).get("hostvars") or {}))
    for spec in groups.values():
        hosts |= set(spec.get("hosts") or [])

    def reach(g, seen):
        if g in seen:
            return set()
        seen.add(g)
        out = set(groups[g].get("hosts") or [])
        for child in groups[g].get("children") or []:
            out |= reach(child, seen)
        return out

    out = {h: {h} for h in hosts}
    out.update({g: reach(g, set()) for g in groups})
    return out


def tracked(repo, *paths):
    """The files git records in repo under paths (relative), read with git_env."""
    rc, out = git(repo, "ls-files", "-z", "--", *paths)
    return [f for f in out.split("\0") if f] if rc == 0 else []


def read(repo, rel):
    try:
        with open(os.path.join(repo, rel), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def route_roles(repo, files):
    """The listed roles and every role they pull in (meta dependencies, include_role, import_role)."""
    have = {f.split("/")[3] for f in files if f.startswith("ops/ansible/roles/") and f.count("/") >= 4}
    todo, seen = list((listed(repo) or {}).keys()), set()
    while todo:
        r = todo.pop()
        if r in seen or r not in have:
            continue
        seen.add(r)
        for f in files:
            if f.startswith(f"ops/ansible/roles/{r}/") and f.endswith((".yml", ".yaml")) and (
                    "/meta/" in f or "include_role" in read(repo, f) or "import_role" in read(repo, f)):
                for m in ROLE_DEP.finditer(read(repo, f)):
                    todo.append(m.group(1) or m.group(2))
    return seen


def tree_env_names(repo):
    """Environment names the route's Ansible files read: lookup('env', 'NAME'), a configured
    *_envvar: NAME (a role reads that name with lookup('env', <var>)), and os.environ in plugins.
    Only files git records, and only the listed roles (route_roles), one-role.yml, ansible.cfg,
    group_vars, host_vars, inventory, modules and plugins."""
    files = tracked(repo, "ops/ansible")
    roles = route_roles(repo, files)
    names = set()
    for f in files:
        parts = f.split("/")[2:]
        top = parts[0]
        if not (f.endswith((".yml", ".yaml", ".j2", ".py", ".ini", ".json", ".cfg"))
                and (top in (PLAY, "ansible.cfg", "group_vars", "host_vars", "inventory", "library", "module_utils")
                     or top.endswith("_plugins") or (top == "roles" and len(parts) > 2 and parts[1] in roles))):
            continue
        text = read(repo, f)
        for rx in (ENV_LOOKUP, ENV_CONFIGURED, ENV_ENVIRON):
            names.update(rx.findall(text))
    return {n for n in names if not EARLY_ENV.fullmatch(n) and not n.startswith(("PYTHON", "ANSIBLE_"))}


def route_goat_names(repo):
    """GOAT_* names the copy's route scripts (ROUTE_SCRIPTS) read, from the files git records."""
    names = set()
    for f in tracked(repo, *ROUTE_SCRIPTS):
        names.update(GOAT_NAME.findall(read(repo, f)))
    return names


def keep(env, repo):
    """The NAME=VALUE pairs of env that the route runs with (env -i)."""
    repo = os.path.realpath(repo)
    names = tree_env_names(repo) | route_goat_names(repo)
    route = set(PINNED) | {"ANSIBLE_CACHE_PLUGIN"} | ANSIBLE_OK | PYTHON_OK | ROUTE_SET
    return [f"{k}={v}" for k, v in sorted(env.items())
            if not EARLY_ENV.fullmatch(k)
            and (k in KEEP_BASE or k.startswith("LC_") or k in route or k in names or STORE_ENV.fullmatch(k)
                 or (v.startswith(REF_SCHEMES) and len(v) > 6))]


def check(repo, args):
    if not on_route(args):
        return
    early_checks(os.environ)
    repo = os.path.realpath(repo)
    usage = f"run from ops/ansible: ../scripts/ansible-preflight.sh -i <inventory> {PLAY} -e goat_one_role=<role> -e goat_one_role_hosts=<group or host>"
    if os.environ.get("GOAT_SKIP_ANSIBLE_PREFLIGHT") == "1":
        refuse(f"{PLAY} does not run with GOAT_SKIP_ANSIBLE_PREFLIGHT=1: the route exists so that a one-role fix runs with every check",
               ["unset GOAT_SKIP_ANSIBLE_PREFLIGHT and re-run; a refusal names what to fix"])
    books, ev, invs = parse(args, usage)
    if [os.path.basename(b) for b in books] != [PLAY]:
        refuse(f"{PLAY} runs alone; this command names the playbooks {books}", [usage])
    same_tree(repo, books, invs, usage)
    roles = listed(repo)
    if roles is None:
        refuse(f"{LIST} is missing, so no role may run through {PLAY}", [usage])
    role = ev.get("goat_one_role", "")
    if not role:
        refuse(f"{PLAY} needs the role on the command line, -e goat_one_role=<role>", [usage, f"the roles it may run are listed in {LIST}"])
    if not ROLE_NAME.fullmatch(role) or role not in roles:
        refuse(f"the role {role!r} is not listed in {LIST}, so it does not run through {PLAY}",
               [f"listed: {', '.join(sorted(roles)) or '(none)'}",
                "a role is listed only when its own play is that role and nothing more; run any other role through its own play"])
    if not os.path.isdir(os.path.join(repo, "ops/ansible/roles", role)):
        refuse(f"the role {role!r} is listed but this tree has no ops/ansible/roles/{role}", [usage])
    allowed = set(ROUTE_VARS) | roles[role][1]
    extra = sorted(k for k in ev if k not in allowed)
    if extra:
        refuse(f"the extra vars {', '.join(extra)} are not listed for {role} in {LIST}, so they do not run through {PLAY}",
               [f"{role} takes: {', '.join(sorted(roles[role][1])) or '(none)'}",
                "a key is listed for a role only when the role's own play documents it; run anything else through the role's own play"])
    hosts = ev.get("goat_one_role_hosts", "")
    if not hosts:
        refuse(f"{PLAY} needs the hosts on the command line, -e goat_one_role_hosts=<group or host>", [usage])
    if not HOSTS.fullmatch(hosts) or "all" in re.split(r"[:,]", hosts):
        refuse(f"goat_one_role_hosts={hosts} is not a plain list of group or host names; {PLAY} runs on the groups or hosts it is "
               "given by name, never all, a pattern, a range or an exclusion", [usage])
    named = re.split(r"[:,]", hosts)
    local = [h for h in named if h.lower() in LOCAL]
    if local:
        refuse(f"goat_one_role_hosts names {', '.join(local)}: {PLAY} does not run on the controller", [usage])
    here = os.path.realpath(os.path.join(repo, "ops/ansible"))
    pycache = pyc_dir()
    known = inventory_hosts(invs, here, usage, pycache)
    unknown = [h for h in named if h not in known]
    if unknown:
        refuse(f"goat_one_role_hosts names {', '.join(unknown)}, which the named inventories ({', '.join(invs)}) do not have, "
               "so the run would do nothing or not what was meant", ["check the name against ansible-inventory --graph", usage])
    if not set().union(*(known[h] for h in named)):
        refuse(f"goat_one_role_hosts={hosts} reaches no host in the named inventories ({', '.join(invs)}), so the run would do nothing",
               ["name a group with hosts in it, or a host, as ansible-inventory --graph shows them", usage])
    print("one-role")
    for line in route_env(here, pycache):
        print(line)


def say(msg):
    print(f"ansible-preflight: {msg}", file=sys.stderr)


def marker(tree):
    """The key=value lines of an assembled tree's .goat-assembled marker."""
    out = {}
    for line in read(tree, ".goat-assembled").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def declared(repo, section, key):
    """A value the checkout's ops/goatbuilder/goatbuilder.yaml declares, read as project-setting.sh
    reads it: the generated file is the operator's configuration, not part of a commit, so the copy
    has none and the route passes on what it says."""
    text = read(repo, "ops/goatbuilder/goatbuilder.yaml")
    value, inside_section = "", False
    for line in text.splitlines():
        if re.match(r"[^ \t#]", line):
            inside_section = bool(re.fullmatch(rf"{section}:[ \t]*(#.*)?", line))
        elif inside_section and line.startswith(f"  {key}:"):
            value = re.sub(r"[ \t]+#.*$", "", line[len(f"  {key}:"):]).strip().strip("'\"")
    return value


def trunk_remote(repo):
    """The trunk remote as project-setting.sh trunk-remote names it: the remote whose URL ends in the
    repository goatbuilder.yaml declares as repo.source, else origin."""
    source = declared(repo, "repo", "source").lower()
    if source:
        for name in git(repo, "remote")[1].split():
            url = git(repo, "remote", "get-url", name)[1].lower()
            url = url[:-4] if url.endswith(".git") else url
            if url.endswith(("/" + source, ":" + source)):
                return name
    return "origin"


def trunk_of(repo, remote, openv, what):
    """The commit of <remote>/main in repo: fetched first unless the run is offline."""
    if openv.get("GOAT_DEPLOY_OFFLINE") != "1":
        rc, err = git(repo, "fetch", "--no-tags", "--quiet", remote, f"+refs/heads/main:refs/remotes/{remote}/main",
                      env=openv, fetch=True)
        if rc != 0:
            refuse(f"the trunk of {what} ({remote}/main) could not be fetched ({err}), so {PLAY} has no reviewed commit to copy",
                   ["check the network and the remote, then re-run",
                    "an islanded site runs with GOAT_DEPLOY_OFFLINE=1 and copies the trunk it has (GB-065)"])
    rc, sha = git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/main^{{commit}}")
    if rc != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        refuse(f"{what} has no {remote}/main, so {PLAY} has no reviewed commit to copy", [f"git -C {repo} fetch {remote}"])
    return sha


def fill(dest, source, remote, sha, url):
    """dest: a fresh repository holding sha, fetched from source's <remote>/main and checked out as main.
    Its one remote is origin (the URL of source's <remote>), so the copy's own preflight finds the trunk
    at origin/main without goatbuilder.yaml."""
    for args in (("init", "-q", "-b", "main", dest),):
        rc, err = git(os.path.dirname(dest), *args)
        if rc != 0:
            refuse(f"the copy could not be made ({err})", ["re-run; nothing was copied"])
    rc, err = git(dest, "fetch", "--no-tags", "--quiet", source, f"+refs/remotes/{remote}/main:refs/remotes/origin/main")
    got = git(dest, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}")[1] if rc == 0 else err
    if got != sha:
        refuse(f"the copy of {remote}/main from {source} is not {sha} ({got})", ["re-run: the trunk moved while it was copied"])
    for args in (("checkout", "--quiet", "-B", "main", sha), ("remote", "add", "origin", url or source)):
        rc, err = git(dest, *args)
        if rc != 0:
            refuse(f"the copy could not be made ({err})", ["re-run; nothing was copied"])


def assemble_env(openv):
    return {k: v for k, v in openv.items()
            if k in KEEP_BASE or k.startswith("LC_") or k == "GOAT_DEPLOY_OFFLINE" or STORE_ENV.fullmatch(k)}


def settings(copy, repo, openv):
    """The secret-store settings and image namespace the operator's checkout declares, which the copy
    cannot read (goatbuilder.yaml, goatlite.yaml and the value files are local files no commit
    records): the copy's own posture.py answers for the checkout, and the answers become the
    environment variables that override them. A variable the operator set wins."""
    # Not the reference prefix: a bare op:// value is refused by `op run`, and the preflight
    # sets bao:// itself for openbao.
    names = ("GOAT_SECRET_STORE", "GOAT_SECRET_ENV_FILE", "GOAT_SECRET_SOPS_FILE", "GOAT_SECRET_GITCRYPT_FILE",
             "GOAT_SECRET_REF_PREFIX", "OP_ACCOUNT")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import posture as p; r = sys.argv[2]; s = p.store(r)\n"
            "f = {'env-file': 'GOAT_SECRET_ENV_FILE', 'sops': 'GOAT_SECRET_SOPS_FILE', 'git-crypt': 'GOAT_SECRET_GITCRYPT_FILE'}.get(s)\n"
            "out = {'GOAT_SECRET_STORE': s, 'OP_ACCOUNT': p.setting('op_account', r)}\n"
            "if f: out[f] = p.store_file(r)\n"
            "sys.stdout.write(''.join(k + '=' + v + '\\0' for k, v in out.items() if v))")
    env = {k: v for k, v in openv.items() if k in names or k in ("GOAT_BUILDER_CONFIG", "GOAT_LITE_CONFIG")}
    env["PATH"] = os.environ.get("PATH", "/usr/bin:/bin")
    env.update({k: v for k, v in git_env().items() if k.startswith("GIT_")})
    try:
        r = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(copy, "ops/secrets"), repo],
                           capture_output=True, text=True, env=env, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        refuse(f"the secret store this checkout declares could not be read ({e})", ["re-run"])
    if r.returncode != 0:
        refuse(f"the secret store this checkout declares could not be read ({(r.stderr.strip().splitlines() or [''])[-1]})",
               ["fix the secrets block of ops/goatbuilder/goatbuilder.yaml, or set GOAT_SECRET_STORE"])
    out = {k: v for k, v in (kv.split("=", 1) for kv in r.stdout.split("\0") if "=" in kv) if k not in openv}
    ns = declared(repo, "repo", "image_namespace")
    registry, _, org = ns.partition("/")
    if registry == "ghcr.io" and org and "GHCR_ORG" not in openv:
        out["GHCR_ORG"] = org
    return out


def operator_refs(src, repo, openv):
    """Secret references from the master worktree's .envrc.local.d/*.refs, as the preflight loads them
    for a worktree that has none (references only: no *.envrc file is sourced on the route)."""
    rc, common = git(src, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if rc != 0:
        return {}
    master = os.path.realpath(os.path.dirname(common))
    d = os.path.join(master, ".envrc.local.d")
    prefix = openv.get("GOAT_SECRET_REF_PREFIX", "")
    out = {}
    if openv.get("GOAT_SECRET_STORE", "1password") == "openbao":
        d = os.path.join(d, "openbao")
        prefix = prefix or "bao://"
        out["GOAT_SECRET_REF_PREFIX"] = prefix
    if master == repo or os.path.isdir(os.path.join(repo, ".envrc.local.d")) or not os.path.isdir(d):
        return out
    prefixes = (prefix,) if prefix else ("op://", "bao://")
    loaded = []
    for name in sorted(os.listdir(d)):
        path = os.path.join(d, name)
        if name.endswith(".envrc"):
            say(f"on {PLAY}, {name} in the master worktree is not sourced: the route takes secret references only")
        if not name.endswith(".refs"):
            continue
        entries = {}
        try:
            if os.path.islink(path) or not os.path.isfile(path):
                raise ValueError()
            with open(path) as fh:
                lines = fh.read().splitlines()
            for line in lines:
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                m = re.fullmatch(r"""\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(['"]?)([A-Za-z0-9:/_.@%+\-]+)\2\s*(?:#.*)?""", line)
                scheme = next((p for p in prefixes if m and m[3].startswith(p)), None)
                if not m or not scheme or len(m[3]) <= len(scheme) or m[1] in entries:
                    raise ValueError()
                entries[m[1]] = m[3]
        except (OSError, ValueError, UnicodeError):
            refuse(f"{name} in the master worktree is not a valid reference file; values withheld", ["fix the file and re-run"])
        for k, ref in entries.items():
            cur = openv.get(k, "")
            if cur and not cur.startswith(("op://", "bao://")) and not (prefix and cur.startswith(prefix)):
                continue
            out[k] = ref
        loaded.append(name)
    if loaded:
        say(f"loaded operator secret references from the master worktree (this worktree has none): {' '.join(loaded)}")
    return out


def bootstrap(repo, args):
    data = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
    openv = dict(kv.split("=", 1) for kv in data.split("\0") if "=" in kv)
    usage = f"run from ops/ansible: ../scripts/ansible-preflight.sh -i <inventory> {PLAY} -e goat_one_role=<role> -e goat_one_role_hosts=<group or host>"
    if not on_route(args):
        refuse(f"bootstrap is only for {PLAY}", [usage])
    early_checks(openv)
    for name in sorted(openv):
        if CONTROL_ENV.fullmatch(name):
            refuse(f"{name} is set; on {PLAY} nothing in the environment picks the trunk or the source, records another "
                   "source, or turns a check off: the route has no switch", [f"unset {name} and re-run; a refusal names what to fix"])
    env_checks(openv)
    openv.pop("GOAT_SECRETS_RESOLVED", None)
    repo = os.path.realpath(repo)
    if os.path.realpath(os.getcwd()) != os.path.join(repo, "ops", "ansible"):
        refuse(f"the route runs from this tree's ops/ansible, not from {os.getcwd()}",
               ["cd ops/ansible && ../scripts/ansible-preflight.sh …", usage])
    folder = tempfile.mkdtemp(prefix="", dir=copy_base(openv.get("HOME", "")))
    tree = os.path.join(folder, "tree")
    try:
        if os.path.isfile(os.path.join(repo, ".goat-assembled")):
            od = marker(repo).get("overlay_path") or marker(repo).get("overlay_dir") or ""
            if not od or git(od, "rev-parse", "--git-dir")[0] != 0:
                refuse(f"this assembled tree's marker names no overlay checkout ({od or 'none'}), so {PLAY} cannot copy the "
                       "overlay's main", ["assemble the tree again from the overlay checkout", usage])
            od = os.path.realpath(od)
            osha = trunk_of(od, "origin", openv, f"the overlay checkout {od}")
            ocopy = os.path.join(folder, "overlay")
            fill(ocopy, od, "origin", osha, git(od, "config", "--get", "remote.origin.url")[1])
            try:
                r = subprocess.run([os.path.join(ocopy, "assemble.sh"), tree], cwd=ocopy, env=assemble_env(openv),
                                   stdout=sys.stderr, timeout=3600)
                rc = r.returncode
            except (OSError, subprocess.TimeoutExpired) as e:
                rc = str(e)
            m = marker(tree)
            if rc != 0 or m.get("overlay_commit") != osha or not m.get("goatcore_ref"):
                refuse(f"the overlay's main ({osha}) did not assemble a tree that records it (assemble.sh: {rc})",
                       ["run the overlay's assemble.sh by hand to see why, then re-run"])
            shown = f"overlay origin/main {osha}, goatcore {m['goatcore_ref']}"
            src = od
        else:
            remote = trunk_remote(repo)
            sha = trunk_of(repo, remote, openv, "this checkout")
            fill(tree, repo, remote, sha, git(repo, "config", "--get", f"remote.{remote}.url")[1])
            shown = f"{remote}/main {sha}"
            src = repo
        with open(os.path.join(folder, "route"), "w") as fh:
            fh.write(shown + "\n")
        env1 = dict(openv)
        env1.update(settings(tree, repo, openv))
        env1.update(operator_refs(src, repo, env1))
        early_checks(env1)
        env_checks(env1)
        kept = keep(env1, tree)
        say(f"one-role route — running from a fresh copy of {shown} ({tree}); nothing else of this checkout is read")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    sys.stdout.write("".join(x + "\0" for x in [folder, tree] + kept + ["--end--"]))


def main(argv):
    if len(argv) >= 3 and argv[0] == "bootstrap" and argv[1] == "--repo" and (len(argv) == 3 or argv[3] == "--"):
        bootstrap(argv[2], argv[4:])
        return 0
    if len(argv) == 3 and argv[0] == "copy" and argv[1] == "--repo":
        if not copy_folder(argv[2]):
            refuse(f"GOAT_ONE_ROLE_COPY is set but {argv[2]} is not a copy the route made; on {PLAY} the route makes its "
                   "own copy of the reviewed commit, and nothing else names one", ["unset GOAT_ONE_ROLE_COPY and re-run"])
        return 0
    if len(argv) == 3 and argv[0] == "keep" and argv[1] == "--copy":
        data = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
        env = dict(kv.split("=", 1) for kv in data.split("\0") if "=" in kv)
        sys.stdout.write("".join(kv + "\0" for kv in keep(env, argv[2])))
        return 0
    if len(argv) == 3 and argv[0] == "env" and argv[1] == "--repo":
        sys.stdout.write("".join(kv + "\0" for kv in keep(os.environ, argv[2])))
        return 0
    if len(argv) < 4 or argv[0] != "check" or argv[1] != "--repo" or (len(argv) > 3 and argv[3] != "--"):
        print("usage: one_role.py check|bootstrap --repo DIR -- <ansible-playbook arguments> | copy|env --repo DIR | keep --copy DIR",
              file=sys.stderr)
        return 2
    check(argv[2], argv[4:])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
