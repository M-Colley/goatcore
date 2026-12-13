#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""goatnet-lock: one holder changes a goatnet at a time.

A lock names a goatbuilder environment (``environments[].name`` in
ops/goatbuilder/goatbuilder.yaml), its holder (person and session), a purpose,
when it was taken and when it expires. join-node, standup and deploy check it
in their phase 0, and ansible-preflight checks it before a play: a change to a
goatnet whose lock another holder holds, unexpired, is refused (GB-510). A lock
that cannot be read refuses the same way (GB-517): the check never passes
because it could not look.

Where it lives. One file per environment, ``locks/<environment>.json``, on the
branch ``goatnet-locks`` of the overlay checkout's ``origin`` (an assembled
tree's overlay is the one its ``.goat-assembled`` marker names; any other tree
is its own overlay). Every machine that deploys has that remote already.

Compare-and-swap. A take or release builds a commit whose parent is the branch
head it read and pushes it without force. git accepts the push only as a fast
forward, so of two writers that read the same head exactly one push lands; the
other is refused, reads again, and finds the lock held. There is no window in
which two holders both succeed. The window that remains is between a check and
the change it guards: a holder that takes the lock after another session's check
passed does not stop that session's run already under way. Take the lock before
starting; the checks stop everyone else.

Usage (from a repository root or an assembled tree):

  goatnet-lock.py take    <environment> --purpose TEXT --for 4h
  goatnet-lock.py release <environment>
  goatnet-lock.py status  [<environment>]
  goatnet-lock.py break   <environment> --reason TEXT
  goatnet-lock.py check   <environment>          # exit 0 free or yours, 3 held, 4 unreadable
  goatnet-lock.py check-groups <group>...        # the environments those inventory groups belong to
  goatnet-lock.py check-play -- <ansible-playbook arguments>

The holder is --holder, else GOAT_LOCK_HOLDER, else the overlay checkout's git
user.email, else user@host. The session is --session, else GOAT_LOCK_SESSION,
else <machine>:<the tree's resolved path>, where <machine> is a hash of this
machine's stable identifier (never the identifier itself, and unchanged when
the machine roams), so two sessions in two worktrees of the
same person are two holders: take the lock from the tree you will run from. A
lock is yours when the holder matches and, where the lock names a session, the
session matches too.

Exit codes: 0 done or free; 1 usage; 3 held by another holder (GB-510);
4 the lock store could not be read or written (GB-517).

An islanded site's run (GOAT_DEPLOY_OFFLINE=1, the drivers' --offline) still
tries the origin, with a short timeout, and a lock held there refuses; only when
the origin cannot be reached do the checks pass, with a line saying the lock was
not checked. A tree that is not the overlay (an assembled tree whose overlay is
missing, or an origin whose push URL is no-push://) is refused in every mode.
Taking and releasing a lock always need the origin.

Writes go only to an overlay. take, release and break refuse a tree with no
.goat-assembled marker whose goatbuilder.yaml declares no environment, or whose
origin is a repository of the public organization (USAREUR-AF): a lock record
names a person, a machine and a path, and never goes to a public repository.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import getpass
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRANCH = "goatnet-locks"
REF = f"refs/heads/{BRANCH}"
TMP_REFS = "refs/goatnet-locks/tmp"
FETCH_LOCK = "goatnet-lock.flock"
OK, USAGE, HELD, UNREADABLE = 0, 1, 3, 4
MAX_FOR = timedelta(days=7)
GIT_TIMEOUT = 60
OFFLINE_TIMEOUT = 10


class StoreError(Exception):
    pass


class NotTheOverlay(StoreError):
    """The tree does not lead to the checkout that carries the locks: refused even offline."""


class FetchLockBusy(StoreError):
    """This checkout's own fetch lock could not be taken: a local failure, not an
    unreachable origin, so refused even offline."""


@dataclass
class Holder:
    holder: str
    session: str = ""


@dataclass
class Outcome:
    code: int
    text: str


def bus_post(text: str) -> None:
    """Best effort: a bus failure never blocks a take or a release."""
    exe = shutil.which("abus")
    if exe:
        subprocess.run([exe, "warn", text], capture_output=True, timeout=10, check=False)


# ---------------------------------------------------------------- where


def overlay_repo(tree: Path) -> Path:
    """The git checkout whose origin carries the locks: an assembled tree's
    overlay, else the tree. An assembled tree whose overlay cannot be found is
    refused: its own origin is goatcore, where no lock lives, so falling back to
    it would read every goatnet as free."""
    marker = tree / ".goat-assembled"
    if not marker.is_file():
        return tree
    for line in marker.read_text().splitlines():
        if line.startswith("overlay_path="):
            p = Path(line.split("=", 1)[1].strip())
            if not p.is_dir():
                raise NotTheOverlay(f"the assembled tree's overlay {p} (.goat-assembled overlay_path) is not there")
            if not (p / ".git").exists():
                raise NotTheOverlay(f"the assembled tree's overlay {p} (.goat-assembled overlay_path) is not a git checkout")
            return p
    raise NotTheOverlay(f"{marker} names no overlay_path")


def environments(tree: Path) -> dict[str, set[str]]:
    """environment name -> its inventory groups, from goatbuilder.yaml."""
    candidates = [tree / "ops/goatbuilder/goatbuilder.yaml"]
    try:
        candidates.append(overlay_repo(tree) / "ops/goatbuilder/goatbuilder.yaml")
    except NotTheOverlay:
        # The tree's own configuration may still name its environments.
        pass
    for p in candidates:
        if p.is_file():
            import yaml  # PyYAML, as the other ops/scripts use; needed only when there is a file to read

            data = yaml.safe_load(p.read_text()) or {}
            return {e["name"]: set(e.get("groups") or []) for e in data.get("environments") or [] if isinstance(e, dict) and e.get("name")}
    return {}


def resolve_env(tree: Path, name: str) -> str:
    """The environment's name as goatbuilder.yaml spells it: a pins-style
    hyphenated goatnet key (zagros-dev for zagros_dev) maps to its underscored entry."""
    envs = environments(tree)
    if name in envs or not envs:
        return name
    alt = name.replace("-", "_")
    return alt if alt in envs else name


def envs_for_groups(envs: dict[str, set[str]], groups: set[str]) -> set[str]:
    return {name for name, gs in envs.items() if gs & groups}


# ---------------------------------------------------------------- the store


class Store:
    """The locks branch on the overlay's origin, read and written through git."""

    def __init__(self, repo: Path, env: dict | None = None):
        self.repo = repo
        self.env = dict(os.environ, **(env or {}))
        self.env.setdefault("GIT_TERMINAL_PROMPT", "0")
        # An islanded run tries the origin briefly rather than waiting a minute.
        self.timeout = OFFLINE_TIMEOUT if offline() else GIT_TIMEOUT
        self._origin_ok = False

    @classmethod
    def open(cls, tree: Path, env: dict | None = None) -> "Store":
        return cls(overlay_repo(tree), env)

    def git(self, *args: str, input: str | None = None, env: dict | None = None) -> str:
        try:
            p = subprocess.run(["git", "-C", str(self.repo), *args], input=input, capture_output=True, text=True,
                               env=dict(self.env, **(env or {})), timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise StoreError(f"git {args[0]}: {e}") from e
        if p.returncode != 0:
            raise StoreError(f"git {args[0]} exited {p.returncode}: {p.stderr.strip()[:300]}")
        return p.stdout

    def check_origin(self) -> None:
        """Refuse an origin that is not the overlay's: an assembled tree's goatcore
        remote is push-disabled as no-push://, and no lock lives there."""
        if self._origin_ok:
            return
        try:
            url = self.git("remote", "get-url", "--push", "origin").strip()
        except StoreError as e:
            raise NotTheOverlay(f"{self.repo} has no origin remote ({e})") from e
        if url.startswith("no-push://"):
            raise NotTheOverlay(f"{self.repo}'s origin is push-disabled ({url}): this is not the overlay checkout that carries the locks")
        self._origin_ok = True

    def fetch(self) -> str | None:
        """The remote branch head (None when the branch does not exist yet).
        The head's commit is fetched only when it is not here already, into a
        ref of this process's own that is deleted again, so concurrent checks
        in worktrees that share refs never contend for one."""
        self.check_origin()
        out = self.git("ls-remote", "origin", REF)
        if not out.strip():
            return None
        sha = out.split()[0]
        # Worktrees share one object store, and a fetch writes the commit
        # before its tree: without the lock, a check here could find the
        # commit of another check's fetch still in progress and read a tree
        # that is not written yet.
        with self.fetch_lock():
            try:
                self.git("cat-file", "-e", f"{sha}^{{commit}}")
                return sha
            except StoreError:
                pass
            tmp = f"{TMP_REFS}/{os.getpid()}-{secrets.token_hex(4)}"
            try:
                self.git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", f"+{REF}:{tmp}")
                return self.git("rev-parse", tmp).strip()
            finally:
                try:
                    self.git("update-ref", "-d", tmp)
                except StoreError:
                    pass

    @contextlib.contextmanager
    def fetch_lock(self):
        """An advisory lock on FETCH_LOCK in the git directory every worktree of
        this repository shares, held while a fetch is looked for and made. It
        ends with the process, a killed one included."""
        common = self.repo / self.git("rev-parse", "--git-common-dir").strip()
        try:
            f = open(common / FETCH_LOCK, "a")
        except OSError as e:
            raise FetchLockBusy(f"{common / FETCH_LOCK}: {e}") from e
        with f:
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise FetchLockBusy(f"another check held {common / FETCH_LOCK} for {self.timeout} s")
                    time.sleep(0.02)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def read_at(self, head: str | None, env_name: str) -> dict | None:
        if head is None:
            return None
        path = f"locks/{env_name}.json"
        names = self.git("ls-tree", "--name-only", head, "locks/")
        if path not in names.split():
            return None
        raw = self.git("cat-file", "-p", f"{head}:{path}")
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError as e:
            raise StoreError(f"{path} on {BRANCH} is not valid JSON: {e}") from e
        if not isinstance(rec, dict):
            raise StoreError(f"{path} on {BRANCH} is not a JSON object")
        for k in ("holder", "purpose", "taken_at", "expires_at"):
            if k not in rec:
                raise StoreError(f"{path} on {BRANCH} lacks {k}")
        try:
            parse_iso(str(rec["expires_at"]))
        except ValueError as e:
            raise StoreError(f"{path} on {BRANCH} has an unreadable expires_at: {e}") from e
        return rec

    def names_at(self, head: str | None) -> list[str]:
        """The environments that have a record at head, read or not."""
        if head is None:
            return []
        return [Path(n).stem for n in self.git("ls-tree", "--name-only", head, "locks/").split() if n.endswith(".json")]

    def raw_at(self, head: str, env_name: str) -> str:
        return self.git("cat-file", "-p", f"{head}:locks/{env_name}.json")

    def read(self, env_name: str) -> dict | None:
        return self.read_at(self.fetch(), env_name)

    def all(self, head: str | None) -> tuple[dict[str, dict], dict[str, str]]:
        """Every record at head, and the environments whose record cannot be read (with why)."""
        out, bad = {}, {}
        for env_name in self.names_at(head):
            try:
                out[env_name] = self.read_at(head, env_name)
            except StoreError as e:
                bad[env_name] = str(e)
        return out, bad

    def write_raw(self, env_name: str, body: str | None, base: str | None, message: str) -> bool:
        """Commit body (None removes the file) on top of base and push without force.
        True when the push landed; False when the branch moved since base was read."""
        self.check_origin()
        with tempfile.TemporaryDirectory() as t:
            idx = {"GIT_INDEX_FILE": str(Path(t) / "index")}
            if base:
                self.git("read-tree", base, env=idx)
            path = f"locks/{env_name}.json"
            if body is None:
                self.git("update-index", "--force-remove", path, env=idx)
            else:
                blob = self.git("hash-object", "-w", "--stdin", input=body).strip()
                self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=idx)
            tree = self.git("write-tree", env=idx).strip()
            ident = {"GIT_AUTHOR_NAME": "goatnet-lock", "GIT_AUTHOR_EMAIL": "goatnet-lock@localhost",
                     "GIT_COMMITTER_NAME": "goatnet-lock", "GIT_COMMITTER_EMAIL": "goatnet-lock@localhost"}
            args = ["commit-tree", tree, "-m", message] + (["-p", base] if base else [])
            commit = self.git(*args, env=ident).strip()
        # No force: the push lands only as a fast-forward of the head read as base.
        # --no-verify: the branch holds lock records only, and the local pre-push
        # hooks guard source pushes to public repositories.
        p = subprocess.run(["git", "-C", str(self.repo), "push", "--quiet", "--no-verify", "origin", f"{commit}:{REF}"],
                           capture_output=True, text=True, env=self.env, timeout=self.timeout)
        if p.returncode == 0:
            return True
        if re.search(r"non-fast-forward|fetch first|rejected|stale info", p.stderr):
            return False
        raise StoreError(f"git push exited {p.returncode}: {p.stderr.strip()[:300]}")

    def write(self, env_name: str, rec: dict | None, base: str | None, message: str) -> bool:
        return self.write_raw(env_name, None if rec is None else json.dumps(rec, indent=2, sort_keys=True) + "\n", base, message)

    def history(self, limit: int = 20) -> str:
        head = self.fetch()
        if head is None:
            return ""
        return self.git("log", f"-{limit}", "--format=%s%n%b", head)


# ---------------------------------------------------------------- records


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def duration(s: str) -> timedelta:
    m = re.fullmatch(r"(\d+)(m|h|d)", (s or "").strip())
    if not m:
        raise ValueError(f"duration must look like 90m, 4h or 2d (got {s!r})")
    n, unit = int(m.group(1)), m.group(2)
    d = {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[unit]
    if d <= timedelta(0) or d > MAX_FOR:
        raise ValueError(f"duration must be more than 0 and at most {MAX_FOR.days}d (got {s!r})")
    return d


def record(who: Holder, purpose: str, span: timedelta, now: datetime | None = None) -> dict:
    t = now or now_utc()
    return {"holder": who.holder, "session": who.session, "purpose": purpose,
            "host": socket.gethostname(), "taken_at": iso(t), "expires_at": iso(t + span)}


def live(rec: dict | None, now: datetime) -> bool:
    return bool(rec) and parse_iso(rec["expires_at"]) > now


def mine(rec: dict, who: Holder) -> bool:
    if rec.get("holder") != who.holder:
        return False
    return not rec.get("session") or rec.get("session") == who.session


def release_command(env_name: str, rec: dict) -> str:
    """The exact command the holder releases this lock with."""
    sess = f"--session {shlex.quote(rec['session'])} " if rec.get("session") else ""
    return f"goatbuilder lock {sess}release {env_name}"


def held_text(env_name: str, rec: dict) -> str:
    sess = f" (session {rec['session']})" if rec.get("session") else ""
    return (f"GB-510: goatnet {env_name} is locked by {rec['holder']}{sess} for: {rec['purpose']}; "
            f"taken {rec['taken_at']}, expires {rec['expires_at']}. Nothing was changed. Wait for its release or "
            f"expiry, or ask the holder, who releases it with: {release_command(env_name, rec)}; "
            f"break it only with a reason: goatbuilder lock break {env_name} --reason '...'")


def unreadable_text(env_name: str, err: Exception) -> str:
    return (f"GB-517: the lock for goatnet {env_name} could not be read or written ({err}). Nothing was changed. "
            f"Check that the overlay checkout's origin is reachable (git ls-remote origin {REF}), then run again.")


# ---------------------------------------------------------------- verbs


def offline() -> bool:
    """An islanded site's run (GOAT_DEPLOY_OFFLINE=1, the drivers' --offline)
    cannot reach the overlay's origin, so the checks cannot read the lock."""
    return os.environ.get("GOAT_DEPLOY_OFFLINE", "") == "1"


OFFLINE_TEXT = ("goatnet lock NOT checked: GOAT_DEPLOY_OFFLINE=1 and the overlay's origin, where the lock "
                "lives, could not be reached")


def head_or_offline(store: Store) -> tuple[str | None, Outcome | None]:
    """The branch head; or, for an islanded run that cannot reach the origin, the
    outcome that passes it. Any other failure is raised: a tree that is not the
    overlay is refused offline too, and a lock the origin holds is honoured."""
    try:
        return store.fetch(), None
    except (NotTheOverlay, FetchLockBusy):
        raise
    except StoreError as e:
        if offline():
            return None, Outcome(OK, f"{OFFLINE_TEXT} ({e})")
        raise


LITE_TEXT = "goatnet lock not checked: a goatlite (goatlite.yaml) is one box and one operator, with no second holder to keep out"


def lite(tree: Path) -> bool:
    """A goatlite tree (ADR 1213): goatlite.yaml at its root, as goat-standup.sh reads it."""
    return (tree / "goatlite.yaml").is_file()


def check(store: Store, env_name: str, who: Holder, now: datetime | None = None, tree: Path | None = None) -> Outcome:
    envs = environments(tree or store.repo)
    if envs and env_name not in envs:
        return Outcome(USAGE, f"goatnet-lock: {env_name} is not an environment in goatbuilder.yaml ({', '.join(sorted(envs))})")
    try:
        head, passed = head_or_offline(store)
        if passed:
            return passed
        rec = store.read_at(head, env_name)
    except StoreError as e:
        return Outcome(UNREADABLE, unreadable_text(env_name, e))
    t = now or now_utc()
    if live(rec, t) and not mine(rec, who):
        return Outcome(HELD, held_text(env_name, rec))
    if live(rec, t):
        return Outcome(OK, f"goatnet {env_name}: the lock is yours until {rec['expires_at']}")
    return Outcome(OK, f"goatnet {env_name}: not locked")


def take(store: Store, env_name: str, who: Holder, purpose: str, span: timedelta, now: datetime | None = None, tree: Path | None = None) -> Outcome:
    envs = environments(tree or store.repo)
    if envs and env_name not in envs:
        return Outcome(USAGE, f"goatnet-lock: {env_name} is not an environment in goatbuilder.yaml ({', '.join(sorted(envs))})")
    if not purpose.strip():
        return Outcome(USAGE, "goatnet-lock: --purpose is required")
    for _ in range(4):
        try:
            head = store.fetch()
            rec = store.read_at(head, env_name)
            t = now or now_utc()
            if live(rec, t) and not mine(rec, who):
                return Outcome(HELD, held_text(env_name, rec))
            new = record(who, purpose, span, t)
            if store.write(env_name, new, head, f"take {env_name}: {who.holder} until {new['expires_at']}\n\n{purpose}"):
                _post(f"LOCK TAKEN goatnet {env_name} by {who.holder} until {new['expires_at']}: {purpose}")
                return Outcome(OK, f"goatnet {env_name}: locked by {who.holder} until {new['expires_at']}")
        except StoreError as e:
            return Outcome(UNREADABLE, unreadable_text(env_name, e))
    return Outcome(UNREADABLE, unreadable_text(env_name, StoreError("the branch kept moving; four attempts lost the race")))


def release(store: Store, env_name: str, who: Holder) -> Outcome:
    for _ in range(4):
        try:
            head = store.fetch()
            rec = store.read_at(head, env_name)
            if rec is None:
                return Outcome(OK, f"goatnet {env_name}: not locked")
            if not mine(rec, who) and live(rec, now_utc()):
                return Outcome(HELD, held_text(env_name, rec))
            if store.write(env_name, None, head, f"release {env_name}: {who.holder}"):
                _post(f"LOCK RELEASED goatnet {env_name} by {who.holder}")
                return Outcome(OK, f"goatnet {env_name}: released")
        except StoreError as e:
            return Outcome(UNREADABLE, unreadable_text(env_name, e))
    return Outcome(UNREADABLE, unreadable_text(env_name, StoreError("the branch kept moving; four attempts lost the race")))


def force_break(store: Store, env_name: str, who: Holder, reason: str) -> Outcome:
    if not reason.strip():
        raise ValueError("break needs --reason")
    for _ in range(4):
        try:
            head = store.fetch()
            if env_name not in store.names_at(head):
                return Outcome(OK, f"goatnet {env_name}: not locked")
            # Not parsed: a record that cannot be read can still be broken. The
            # commit keeps what it said, verbatim.
            raw = store.raw_at(head, env_name)
            try:
                was = str(json.loads(raw).get("holder", "?"))
            except (ValueError, AttributeError):
                was = "an unreadable record"
            msg = f"break {env_name}: {who.holder} broke {was}'s lock\n\nreason: {reason}\nwas:\n{raw[:2000]}"
            if store.write(env_name, None, head, msg):
                _post(f"LOCK BROKEN goatnet {env_name} by {who.holder} (held by {was}): {reason}")
                return Outcome(OK, f"goatnet {env_name}: {was}'s lock broken; reason recorded")
        except StoreError as e:
            return Outcome(UNREADABLE, unreadable_text(env_name, e))
    return Outcome(UNREADABLE, unreadable_text(env_name, StoreError("the branch kept moving; four attempts lost the race")))


def check_play(store: Store, who: Holder, play_args: list[str], inventory=None, tree: Path | None = None, now: datetime | None = None) -> Outcome:
    """Refuse a play whose hosts belong to a goatnet another holder has locked.
    The inventory is read only when such a lock exists; a tree whose
    goatbuilder.yaml declares no environments has no goatnet to lock."""
    envs = environments(tree or store.repo)
    if not envs:
        return Outcome(OK, "goatbuilder.yaml declares no environments; no goatnet lock applies")
    try:
        head, passed = head_or_offline(store)
        if passed:
            return passed
        locks, bad = store.all(head)
    except StoreError as e:
        return Outcome(UNREADABLE, unreadable_text("(any)", e))
    t = now or now_utc()
    foreign = {n: r for n, r in locks.items() if live(r, t) and not mine(r, who)}
    # A record that cannot be read holds its own environment only: it refuses a
    # play that touches that goatnet and no other.
    if not foreign and not bad:
        return Outcome(OK, "no goatnet is locked by another holder")
    try:
        groups = (inventory or play_groups)(play_args)
    except Exception as e:  # noqa: BLE001 — any failure to read the inventory refuses
        return Outcome(UNREADABLE, unreadable_text(", ".join(sorted(set(foreign) | set(bad))), StoreError(f"the play's inventory could not be read: {e}")))
    touched = envs_for_groups(envs, groups)
    if touched & set(bad):
        return Outcome(UNREADABLE, "\n".join(unreadable_text(n, StoreError(bad[n])) for n in sorted(touched & set(bad))))
    hit = touched & set(foreign)
    if hit:
        return Outcome(HELD, "\n".join(held_text(n, foreign[n]) for n in sorted(hit)))
    return Outcome(OK, "the play touches no goatnet locked by another holder")


def play_groups(play_args: list[str]) -> set[str]:
    """The inventory groups of the hosts an ansible-playbook command line targets."""
    inv, limit = [], None
    i = 0
    while i < len(play_args):
        a = play_args[i]
        if a in ("-i", "--inventory", "--inventory-file") and i + 1 < len(play_args):
            inv += ["-i", play_args[i + 1]]
            i += 2
            continue
        if a.startswith("--inventory="):
            inv += ["-i", a.split("=", 1)[1]]
        elif a in ("-l", "--limit") and i + 1 < len(play_args):
            limit = play_args[i + 1]
            i += 2
            continue
        elif a.startswith("--limit="):
            limit = a.split("=", 1)[1]
        i += 1
    cmd = ["ansible-inventory", *inv, "--list"] + (["--limit", limit] if limit else [])
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"{shlex.join(cmd)} exited {p.returncode}: {p.stderr.strip()[:200]}")
    return groups_of_inventory(json.loads(p.stdout))


def groups_of_inventory(data: dict) -> set[str]:
    """Every group, parents included, holding a host of an `ansible-inventory
    --list` document. The hosts are every group's hosts (a host with no variables
    is absent from _meta.hostvars) together with _meta.hostvars."""
    direct = {g: set(v.get("hosts") or []) for g, v in data.items() if g != "_meta" and isinstance(v, dict)}
    children = {g: set(v.get("children") or []) for g, v in data.items() if g != "_meta" and isinstance(v, dict)}
    hosts = set().union(*direct.values()) if direct else set()
    hosts |= set((data.get("_meta") or {}).get("hostvars", {}).keys())

    def under(g: str, seen: frozenset = frozenset()) -> set[str]:
        if g in seen:
            return set()
        out = set(direct.get(g, set()))
        for c in children.get(g, set()):
            out |= under(c, seen | {g})
        return out

    return {g for g in direct if under(g) & hosts}


def _post(text: str) -> None:
    try:
        bus_post(text)
    except Exception:  # noqa: BLE001 — best effort by design
        pass


# ---------------------------------------------------------------- cli


def default_holder(repo: Path) -> str:
    h = os.environ.get("GOAT_LOCK_HOLDER", "").strip()
    if h:
        return h
    try:
        e = subprocess.run(["git", "-C", str(repo), "config", "user.email"], capture_output=True, text=True, timeout=10).stdout.strip()
        if e:
            return e
    except (OSError, subprocess.TimeoutExpired):
        # Use the local account and host when git cannot supply a holder.
        pass
    return f"{getpass.getuser()}@{socket.gethostname()}"


def _raw_machine_id() -> str:
    """This machine's stable identifier: IOPlatformUUID on macOS, /etc/machine-id
    on Linux; the host name only where neither exists."""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
            if m:
                return m.group(1)
        except (OSError, subprocess.TimeoutExpired):
            # Try the machine-id files if macOS did not supply a UUID.
            pass
    for f in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            v = Path(f).read_text().strip()
            if v:
                return v
        except OSError:
            # Try the next machine-id file, then use the host name.
            pass
    return socket.gethostname()


def machine_id() -> str:
    """A hash of this machine's stable identifier: the same wherever the machine
    roams, and never the identifier itself."""
    return hashlib.sha256(("goatnet-lock:" + _raw_machine_id()).encode()).hexdigest()[:12]


def default_session(tree: Path) -> str:
    """GOAT_LOCK_SESSION, else this machine and the tree's resolved path: two
    worktrees of one person are two sessions."""
    return os.environ.get("GOAT_LOCK_SESSION", "").strip() or f"{machine_id()}:{tree.resolve()}"


# The organization's path on any host: a clone's URL may name GitHub through an
# SSH host alias (ssh://git@<alias>/USAREUR-AF/...).
PUBLIC_ORG = re.compile(r"[:/]USAREUR-AF/", re.I)


def write_refusal(tree: Path, store: "Store") -> str | None:
    """Why take, release and break must not write from this tree, or None. A tree
    with no .goat-assembled marker is its own overlay; one that declares no
    environment, or whose origin is a public-organization repository, is a plain
    goatcore clone, and a lock record (a person, a machine, a path) never goes there."""
    if (tree / ".goat-assembled").is_file():
        return None
    if not environments(tree):
        return (f"goatnet-lock: {tree} declares no environment in ops/goatbuilder/goatbuilder.yaml, so it is not an "
                f"overlay; take, release and break run from an assembled tree (or the overlay checkout)")
    urls = []
    for args in (("config", "--get", "remote.origin.url"), ("remote", "get-url", "origin"), ("remote", "get-url", "--push", "origin")):
        try:
            urls.append(store.git(*args).strip())
        except StoreError:
            # Check the other origin URLs if this lookup fails.
            pass
    url = next((u for u in urls if PUBLIC_ORG.search(u)), "")
    if url:
        return (f"goatnet-lock: {tree}'s origin is a public repository ({url}); a lock record names a person, a machine "
                f"and a path, so take, release and break run from an assembled tree (or the overlay checkout)")
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="goatnet-lock", description="one holder changes a goatnet at a time")
    ap.add_argument("--repo", default=os.getcwd(), help="a repository root or an assembled tree (default: the current directory)")
    ap.add_argument("--holder", default=None)
    ap.add_argument("--session", default=None)
    sub = ap.add_subparsers(dest="verb", required=True)
    t = sub.add_parser("take")
    t.add_argument("environment")
    t.add_argument("--purpose", required=True)
    t.add_argument("--for", dest="span", required=True)
    for v in ("release", "check"):
        sub.add_parser(v).add_argument("environment")
    s = sub.add_parser("status")
    s.add_argument("environment", nargs="?")
    b = sub.add_parser("break")
    b.add_argument("environment")
    b.add_argument("--reason", required=True)
    g = sub.add_parser("check-groups")
    g.add_argument("groups", nargs="+")
    p = sub.add_parser("check-play")
    p.add_argument("play_args", nargs=argparse.REMAINDER)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return USAGE if e.code else OK
    tree = Path(a.repo).resolve()
    if a.verb in ("check", "check-groups", "check-play") and lite(tree):
        print(LITE_TEXT)
        return OK
    try:
        store = Store.open(tree)
    except StoreError as e:
        print(unreadable_text(getattr(a, "environment", None) or "(any)", e), file=sys.stderr)
        return UNREADABLE
    if getattr(a, "environment", None):
        a.environment = resolve_env(tree, a.environment)
    who = Holder(a.holder or default_holder(store.repo), a.session if a.session is not None else default_session(tree))
    if a.verb in ("take", "release", "break"):
        why = write_refusal(tree, store)
        if why:
            print(why, file=sys.stderr)
            return USAGE
    if a.verb == "take":
        try:
            span = duration(a.span)
        except ValueError as e:
            print(f"goatnet-lock: {e}", file=sys.stderr)
            return USAGE
        out = take(store, a.environment, who, a.purpose, span, tree=tree)
    elif a.verb == "release":
        out = release(store, a.environment, who)
    elif a.verb == "check":
        out = check(store, a.environment, who, tree=tree)
    elif a.verb == "break":
        try:
            out = force_break(store, a.environment, who, a.reason)
        except ValueError as e:
            print(f"goatnet-lock: {e}", file=sys.stderr)
            return USAGE
    elif a.verb == "check-groups":
        envs = envs_for_groups(environments(tree), set(a.groups))
        results = [check(store, e, who, tree=tree) for e in sorted(envs)] or [Outcome(OK, "the groups belong to no goatnet in goatbuilder.yaml")]
        out = Outcome(max(r.code for r in results), "\n".join(r.text for r in results))
    elif a.verb == "check-play":
        args = a.play_args[1:] if a.play_args[:1] == ["--"] else a.play_args
        out = check_play(store, who, args, tree=tree)
    else:  # status
        try:
            head = store.fetch()
            if a.environment is None:
                recs, bad = store.all(head)
            else:
                recs, bad = {}, {}
                try:
                    recs[a.environment] = store.read_at(head, a.environment)
                except StoreError as e:
                    if isinstance(e, NotTheOverlay):
                        raise
                    bad[a.environment] = str(e)
        except StoreError as e:
            print(unreadable_text(a.environment or "(any)", e))
            return UNREADABLE
        t0 = now_utc()
        for n in sorted(recs):
            r = recs[n]
            if not live(r, t0):
                print(f"{n}: not locked")
            else:
                sess = f" session {r['session']}" if r.get("session") else ""
                print(f"{n}: locked by {r['holder']}{sess} until {r['expires_at']}: {r['purpose']}")
        for n in sorted(bad):
            print(f"{n}: the record cannot be read ({bad[n]}); a play on it is refused until it is broken: goatbuilder lock break {n} --reason '...'")
        if not recs and not bad:
            print("no goatnet is locked")
        return OK
    print(out.text, file=sys.stderr if out.code else sys.stdout)
    return out.code


if __name__ == "__main__":
    sys.exit(main())
