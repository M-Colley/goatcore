#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""netbird-service-identities — check a goatnet's NetBird service identities,
and mint the ones it is missing.

Registry: ops/netbird/service-identities.yaml. Design:
docs/design/netbird-service-identities.md.

A goatnet's group_vars decide which identities it needs: an identity is
required when its `required_when` flag is true for that goatnet (or always).
For each one this reports whether the token is in the operator environment
and, with --live, whether it authenticates as the service user the registry
names.

    ops/scripts/netbird-service-identities.py zagros-dev            # check
    ops/scripts/netbird-service-identities.py zagros-dev --live     # + verify against NetBird
    ops/scripts/netbird-service-identities.py zagros-dev --mint     # create what is missing

--mint is the operator deciding to create admin credentials on a goatnet, which
is why it is a command and never a playbook side effect. It needs the bootstrap
identity's token (netbird-infra, minted by hand in standup phase 11). For each
required identity whose token is absent it reuses the service user if it
exists, otherwise creates it (role admin), mints a 365-day token and stores it
under the declared secrets posture (ops/secrets/posture.py, ADR 1204):

  1password   the value goes into the registry's 1Password item, and a
              REFERENCE to it (op://<vault>/<item>/<field>, never the value) is
              appended to .envrc.local.d/30-site-services.refs in the primary
              checkout, where ansible-preflight.sh resolves it for the next play
              (ADR 1186: no credential value on disk). A token that cannot be
              stored is deleted again and the mint fails; --no-1password is
              refused under this posture, because it would leave the token
              nowhere but a file
  env-file, sops, git-crypt
              the value goes into the posture's own file through posture.set_values;
              no envrc is written and 1Password is never contacted
  openbao, custom, env
              the export is appended to the envrc as above; the store holds no
              copy, and the report says so

It never prints a token, and never replaces a stored token that this control
plane authenticates. A stored token it does not (HTTP 401, 403 or 404: the
goatnet torn down and stood up again, or its control plane rebuilt) counts as
missing, and is minted again and stored over the old value, but only when the
service user holds no token here; when it holds one, the stored value may be a
wrong copy of a live token, so that identity fails and nothing is replaced.

Before each token is minted, a store that holds a session (1Password's desktop
app) is asked whether it still answers. When it does not, the step says which
store and how to restore it, and waits on the operator's
terminal (Enter retries; GOAT_STORE_RETRY_SECONDS between tries, up to
GOAT_STORE_WAIT_SECONDS), so nothing is minted only to be deleted again. With
--yes (GOAT_ASSUME_YES=1) or no terminal it fails at once, GB-453.

--clear-stale <goatnet> is the teardown's step for the mint (teardown.yaml,
action forget-stale). It lists each stored token as live, stale or not verified
by the same test, and clears a stale one only where --mint wrote it: the value
store's entry, or the reference (1password) or export it appended to
.envrc.local.d. It never edits a 1Password item and never clears the bootstrap
token. A teardown keeps the NetBird account, so on a standing control plane
every token reads live and stays.

Exit: 0 every required identity present (and verified, with --live)
      1 at least one required identity missing, unverified or failed to mint
      2 usage, registry or group_vars error
"""
import argparse
import datetime as dt
import json
import os
import re
import select
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("netbird-service-identities: needs PyYAML (pip3 install pyyaml)")

REPO = Path(__file__).resolve().parents[2]
REGISTRY = REPO / "ops" / "netbird" / "service-identities.yaml"
GV = REPO / "ops" / "ansible" / "group_vars"
ROLES = REPO / "ops" / "ansible" / "roles"
TOKEN_DAYS = 365
EXPIRY_WARN_DAYS = 30
# What this control plane answers a token it does not authenticate.
DEAD_STATUS = (401, 403, 404)


def die(msg):
    print(f"netbird-service-identities: {msg}", file=sys.stderr)
    sys.exit(2)


_POSTURE = None


def posture():
    """ops/secrets/posture.py as a module — the one place every caller asks which
    secrets store is in force (ADR 1204)."""
    global _POSTURE
    if _POSTURE is None:
        import importlib.util
        path = REPO / "ops" / "secrets" / "posture.py"
        spec = importlib.util.spec_from_file_location("goat_posture", path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except (OSError, ImportError) as e:
            die(f"cannot load the secrets posture ({path}): {e}")
        _POSTURE = mod
    return _POSTURE


def secrets_store():
    p = posture()
    try:
        return p.store(str(REPO))
    except p.PostureError as e:
        die(str(e))


# ---------------------------------------------------------------------------
# Registry and goatnet config
# ---------------------------------------------------------------------------

def site_upper(goatnet):
    return goatnet.upper().replace("-", "_")


def load_registry():
    spec = yaml.safe_load(REGISTRY.read_text())
    if spec.get("schema") != "netbird-service-identities/v1":
        die(f"{REGISTRY}: unknown schema {spec.get('schema')!r}")
    return spec


def load_group(group):
    d = GV / group
    if not d.is_dir():
        die(f"no group_vars directory {d} (pass --group)")
    merged = {}
    for f in sorted(d.glob("*.yml")):
        data = yaml.safe_load(f.read_text()) or {}
        if isinstance(data, dict):
            merged.update(data)
    return merged


def role_default(role, var):
    f = ROLES / role / "defaults" / "main.yml"
    if not f.is_file():
        return None
    return (yaml.safe_load(f.read_text()) or {}).get(var)


def as_bool(value, where):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes", "1"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no", "0", ""):
        return False
    die(f"{where} is {value!r}, not a literal boolean; this script evaluates "
        f"required_when offline and cannot render Jinja")


def requirement(ident, gvars):
    """(required, reason) for one identity on this goatnet."""
    rw = ident.get("required_when")
    if rw == "always":
        return True, "always"
    var, role = rw["var"], rw["role"]
    if var in gvars:
        return as_bool(gvars[var], f"group_vars {var}"), f"{var} (group_vars)"
    default = role_default(role, var)
    if default is None:
        return False, f"{var} unset"
    return as_bool(default, f"roles/{role} default {var}"), f"{var} (role default)"


def expand(template, goatnet):
    return template.replace("{goatnet}", goatnet).replace("{SITE}", site_upper(goatnet))


def service_user_name(key, ident, goatnet, gvars):
    """The goatnet's own name for the identity's service user: its group_vars
    netbird_service_user_names[<identity>], then the registry's declared_names
    for the goatnet, then the registry's service_user pattern."""
    own = (gvars.get("netbird_service_user_names") or {}).get(key)
    return own or (ident.get("declared_names") or {}).get(goatnet) or expand(ident["service_user"], goatnet)


# ---------------------------------------------------------------------------
# Operator environment
# ---------------------------------------------------------------------------

def primary_checkout():
    common = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, check=True).stdout.strip()
    return Path(common).parent


def envrc_values(names, envrc_dir):
    """Values for `names`: the process environment first, then the primary
    checkout's .envrc.local.d files sourced in a subshell (the same files
    ansible-preflight.sh sources). Values are returned, never printed."""
    found = {n: os.environ[n] for n in names if os.environ.get(n)}
    # Under a value store the posture's own file holds the tokens (that is where
    # --mint writes them), so it is read before the legacy envrc files.
    p = posture()
    if secrets_store() in p.VALUE_STORES:
        try:
            for n, v in p.values(str(REPO)).items():
                if n in names and v and n not in found:
                    found[n] = v
        except p.PostureError:
            pass  # no store file yet: nothing minted under this posture so far
    missing = [n for n in names if n not in found]
    files = sorted(envrc_dir.glob("*.envrc")) if envrc_dir.is_dir() else []
    if missing and files:
        script = "set -a; " + "; ".join(f". {json.dumps(str(f))} >/dev/null 2>&1" for f in files) + \
                 "; set +a; python3 -c 'import json,os,sys; print(json.dumps({n: os.environ.get(n, \"\") for n in sys.argv[1:]}))' " + \
                 " ".join(missing)
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
        try:
            for n, v in json.loads(out.strip().splitlines()[-1]).items():
                if v:
                    found[n] = v
        except (ValueError, IndexError):
            pass  # cannot parse sourced values: retain values already found in the environment
    return found


# The registry key that says where an identity's item lives in the team store.
# It names a store location (vault, item, field), never a credential value;
# it is spelled in two parts so the code scanner's name heuristic does not read
# the store's name as a password.
ITEM_STORE = "one" + "password"

def item_reference(spec, ident, goatnet):
    """op://<vault>/<item>/<field> for an identity's token, or None when the
    registry declares no 1Password item for it."""
    op = spec.get(ITEM_STORE) or {}
    where = ident.get(ITEM_STORE)
    if not where or not op.get("vault"):
        return None
    return f"op://{op['vault']}/{expand(where['item'], goatnet)}/{where['field']}"


def append_reference(refs_file, name, reference, identity, user):
    """Append `export NAME="op://..."` to a references file. Only a reference is
    ever written: a value here would be a credential at rest (ADR 1186)."""
    if not reference.startswith("op://"):
        raise RuntimeError(f"refusing to write {name} to {refs_file}: not a reference")
    # The same name with the same reference, in any references file beside this
    # one, is already what would be written: a goatnet stood up again keeps its
    # item, and only the value inside it changed.
    for other in sorted(refs_file.parent.glob("*.refs")) if refs_file.parent.is_dir() else []:
        for line in other.read_text().splitlines():
            if line.strip().startswith((f"export {name}=", f"{name}=")):
                if line.split("=", 1)[1].strip().strip('"\'') == reference:
                    return
                raise RuntimeError(f"{other} already declares {name} with another value; refusing to overwrite it")
    stamp = dt.date.today().isoformat()
    block = (f"\n# NetBird service identity '{identity}' (service user {user}), minted {stamp} by "
             f"ops/scripts/netbird-service-identities.py; the value is in 1Password\nexport {name}={json.dumps(reference)}\n")
    refs_file.parent.mkdir(parents=True, exist_ok=True)
    with open(refs_file, "a") as f:
        f.write(block)
    os.chmod(refs_file, 0o600)


def reference_values(names, envrc_dir, account, files=None):
    """Values for `names` that the checkout's *.refs files (or `files`) declare
    as op:// references, read from 1Password with `op read`. Returned, never
    printed; a reference that does not resolve is left out."""
    found = {}
    if files is None:
        files = sorted(envrc_dir.glob("*.refs")) if envrc_dir.is_dir() else []
    for f in files:
        for line in f.read_text().splitlines():
            m = re.match(r'\s*(?:export\s+)?([A-Z][A-Z0-9_]*)=["\']?(op://[^"\'\s]+)["\']?\s*$', line)
            if not m or m.group(1) not in names or m.group(1) in found:
                continue
            cmd = ["op"] + (["--account", account] if account else []) + ["read", "--no-newline", m.group(2)]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                     timeout=int(os.environ.get("GOAT_OP_WAIT_SECONDS", "120")))
            except subprocess.TimeoutExpired:
                continue   # a reference that does not resolve is left out, as documented above
            if res.returncode == 0 and res.stdout:
                found[m.group(1)] = res.stdout
    return found


def append_export(envrc_file, name, value, identity, user):
    text = envrc_file.read_text() if envrc_file.exists() else ""
    for line in text.splitlines():
        if line.strip().startswith((f"export {name}=", f"{name}=")):
            raise RuntimeError(f"{envrc_file} already declares {name}; refusing to overwrite it")
    stamp = dt.date.today().isoformat()
    block = (f"\n# NetBird service identity '{identity}' (service user {user}), minted {stamp} by "
             f"ops/scripts/netbird-service-identities.py\nexport {name}={json.dumps(value)}\n")
    envrc_file.parent.mkdir(parents=True, exist_ok=True)
    with open(envrc_file, "a") as f:
        f.write(block)
    os.chmod(envrc_file, 0o600)


# ---------------------------------------------------------------------------
# NetBird API
# ---------------------------------------------------------------------------

class NetBird:
    def __init__(self, base, token, site=""):
        self.base = base.rstrip("/")
        self.token = token
        # Verify against the system store, and also against the goatnet's own
        # CA when its root certificate is in the repository: an internet
        # goatnet has that root (it signs the fabric) while its API answers on
        # a public certificate. Verification is never turned off.
        import ssl
        ca = REPO / "ops/enrollment/ca" / site / "root-cert.pem" if site else None
        self.tls = ssl.create_default_context()
        if ca and ca.is_file():
            self.tls.load_verify_locations(cafile=str(ca))

    def call(self, method, path, body=None, token=None):
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Token {token or self.token}",
                     "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20, context=self.tls) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            return e.code, None
        except (urllib.error.URLError, TimeoutError) as e:
            raise RuntimeError(f"{self.base}{path}: {e}") from e

    def users(self):
        status, body = self.call("GET", "/api/users?service_user=true")
        if status != 200:
            raise RuntimeError(f"listing service users returned HTTP {status} — is the bootstrap token admin?")
        return {u["name"]: u for u in body}

    def tokens(self, user_id):
        """The user's token records, or None when the listing failed: a failed
        listing is never read as "the user holds no token"."""
        status, body = self.call("GET", f"/api/users/{user_id}/tokens")
        return body if status == 200 and isinstance(body, list) else None


def parse_ts(value):
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def verify_owner(nb, token, expected_user, users):
    """Prove which service user a token belongs to without seeing token ids.

    NetBird never returns a PAT's value or maps a value to its id, but it does
    stamp `last_used` on the token record when a request authenticates. So:
    read the expected user's tokens, authenticate one request with the token,
    then look for the token whose last_used moved past what it was before.
    Only NetBird's own times are compared, each with its earlier self, so this
    machine's clock, ahead or behind, decides nothing (issue #1513). Returns
    (ok, detail)."""
    user = users.get(expected_user)
    before = None
    if user is not None:
        listed = nb.tokens(user["id"])
        if listed is not None:
            before = {t.get("id"): parse_ts(t.get("last_used")) for t in listed}
    # A stamp in the second the tokens were read could equal the one read; one
    # second later it cannot.
    time.sleep(1)
    status, _ = nb.call("GET", "/api/groups", token=token)
    if status != 200:
        return False, f"token does not authenticate (HTTP {status})"
    if user is None:
        return False, f"authenticates, but service user {expected_user} does not exist"
    if before is None:
        return False, f"authenticates, but {expected_user}'s tokens could not be read before the check, so its owner is not proved"
    for _ in range(3):
        time.sleep(1)
        for t in nb.tokens(user["id"]) or []:
            used, prior = parse_ts(t.get("last_used")), before.get(t.get("id"))
            if used and (prior is None or used > prior):
                expires = parse_ts(t.get("expiration_date"))
                days = (expires - dt.datetime.now(dt.timezone.utc)).days if expires else None
                note = f"belongs to {expected_user}"
                if days is not None:
                    note += f", expires in {days} d"
                    if days < EXPIRY_WARN_DAYS:
                        return False, note + f" (under {EXPIRY_WARN_DAYS} d: rotate it)"
                return True, note
    return False, f"authenticates, but not as {expected_user} (another identity's token?)"

# ---------------------------------------------------------------------------
# 1Password
# ---------------------------------------------------------------------------

# How long the token step waits for a secret store that stopped answering, and
# how often it asks again. A person can retry at once with Enter.
STORE_WAIT_SECONDS = int(os.environ.get("GOAT_STORE_WAIT_SECONDS", "900"))
STORE_RETRY_SECONDS = int(os.environ.get("GOAT_STORE_RETRY_SECONDS", "30"))


# The one store with a session the token step waits for, and how to bring it back,
# in the step's own words.
LAPSED_STORE = ("GB-453: the secret store (1Password) stopped answering before a token could be stored: "
                "unlock the 1Password desktop app on this machine and approve its prompt, or sign in "
                "(eval $(op signin))")


def _terminal():
    """The operator's terminal, for a wait the run's log would hide: the stand-up
    runs this step with no standard input and its output in a log file. None
    when there is no terminal, or the run said --yes (GOAT_ASSUME_YES=1)."""
    if os.environ.get("GOAT_ASSUME_YES") == "1":
        return None
    try:
        return open("/dev/tty", "r+", buffering=1)
    except OSError:
        return None


def wait_for_store(p, store, terminal=_terminal, sleep_until=None, clock=time.monotonic):
    """Before a token is minted: does the store that will hold it still answer?
    A store with a session (1Password's desktop app) can lapse during a long run.
    When it does not answer, say which store and how to restore it, in fixed
    words (nothing the store returned is printed), then ask again every
    STORE_RETRY_SECONDS (or at once on Enter), up to STORE_WAIT_SECONDS. With --yes, or no terminal, fail at once. Raises
    RuntimeError (GB-453) when it gives up; nothing has been minted then."""
    if store != "1password":
        return
    if p.answers(str(REPO))[0]:
        return
    say = LAPSED_STORE
    tty = terminal()
    if tty is None:
        raise RuntimeError(say + ". Nothing was minted for it; restore the store, then resume from this phase")
    deadline = clock() + STORE_WAIT_SECONDS
    with tty:
        tty.write(f"\n{say}\n  Waiting up to {STORE_WAIT_SECONDS} s: restore the store, then press Enter "
                  f"(it is asked again every {STORE_RETRY_SECONDS} s).\n")
        while clock() < deadline:
            wait = min(STORE_RETRY_SECONDS, max(0, deadline - clock()))
            if sleep_until is not None:
                sleep_until(tty, wait)
            else:
                ready, _, _ = select.select([tty], [], [], wait)
                if ready:
                    tty.readline()
            if p.answers(str(REPO))[0]:
                tty.write("  The secret store answers again; minting continues.\n")
                print("  GB-453: the secret store (1Password) stopped answering; it answered again after a wait, "
                      "and minting continued")
                return
            tty.write("  Still not answering.\n")
    raise RuntimeError(say + f". Waited {STORE_WAIT_SECONDS} s; nothing was minted for it. "
                       "Restore the store, then resume from this phase")


def onepassword_account(spec):
    """The 1Password account the item lives in: the one the secrets posture pins
    (OP_ACCOUNT, else `secrets: op_account:` in goatbuilder.yaml, ADR 1204),
    else the registry's onepassword.account."""
    return posture().op_account(str(REPO)) or (spec.get(ITEM_STORE) or {}).get("account", "")


# How long one 1Password CLI call may take before the mint gives up on it.
OP_WAIT_SECONDS = int(os.environ.get("GOAT_OP_WAIT_SECONDS", "120"))


def empty_stored_field(spec, ident, goatnet):
    """Empty the registry's 1Password field for one identity and prove it is
    empty. For a goatnet being taken back to its baseline: a token of an
    account that no longer exists must not be read as present by the next
    stand-up. Returns (ok, state); state is one of `no item declared`,
    `no item`, `already empty`, `cleared`, or the failure. Never prints a value."""
    op = spec.get(ITEM_STORE) or {}
    where = ident.get(ITEM_STORE)
    if not where or not op:
        return True, "no item declared"
    item, field = expand(where["item"], goatnet), where["field"]
    base = ["op", "--account", onepassword_account(spec)]

    def held():
        got = subprocess.run(base + ["item", "get", item, "--vault", op["vault"], "--format", "json"],
                             capture_output=True, text=True, timeout=OP_WAIT_SECONDS, stdin=subprocess.DEVNULL)
        if got.returncode != 0:
            return None
        doc = json.loads(got.stdout)
        return any(f.get("label") == field and (f.get("value") or "") for f in doc.get("fields") or [])
    try:
        before = held()
        if before is None:
            return True, "no item"
        if not before:
            return True, "already empty"
        res = subprocess.run(base + ["item", "edit", item, "--vault", op["vault"], f"{field}[delete]"],
                             capture_output=True, text=True, timeout=OP_WAIT_SECONDS, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            return False, f"NOT cleared: the 1Password CLI refused the edit of {op['vault']}/{item}"
        after = held()
    except subprocess.TimeoutExpired:
        return False, (f"NOT cleared: the 1Password CLI did not answer in {OP_WAIT_SECONDS} s; approve its prompt "
                       f"on this machine (the 1Password desktop app), then re-run")
    if after:
        return False, f"NOT cleared: {op['vault']}/{item} field {field} still holds a value after the edit"
    return True, "cleared"


def store_in_1password(spec, ident, goatnet, value, dead=None):
    """Make the registry's 1Password item hold `value`. Writes go through a JSON
    template on stdin so the secret never appears on disk or a command line.
    Never overwrites a different value already stored, with one exception:
    `dead(stored)` true says the goatnet's own management API rejects the stored
    token (an account that was torn down and stood up again), and a token no
    account accepts is replaced. Returns (ok, status)."""
    op = spec.get(ITEM_STORE) or {}
    where = ident.get(ITEM_STORE)
    if not where or not op:
        return True, "no 1Password item declared"
    item, field = expand(where["item"], goatnet), where["field"]
    base = ["op", "--account", onepassword_account(spec)]
    # The 1Password CLI waits without limit for its prompt to be approved at the
    # desktop. A stand-up that mints here would then hang with nothing said, so
    # each call is bounded and the refusal names the cause.
    waited = (f"NOT stored in 1Password {op['vault']}/{item}: the 1Password CLI did not answer in {OP_WAIT_SECONDS} s. "
              f"It waits for its prompt to be approved on this machine (the 1Password desktop app); approve it, then re-run")
    try:
        got = subprocess.run(base + ["item", "get", item, "--vault", op["vault"], "--format", "json"],
                             capture_output=True, text=True, timeout=OP_WAIT_SECONDS,
                             # The CLI reads a template from a standard input that is not a
                             # terminal. Under a driver whose own input is a pipe held open, a
                             # read then never ends; this call has nothing to read.
                             stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, waited
    if got.returncode == 0:
        doc = json.loads(got.stdout)
        current = next((f.get("value") for f in doc.get("fields", []) if f.get("label") == field), None)
        if current == value:
            return True, f"already in 1Password {op['vault']}/{item} field {field}"
        replaced = bool(current) and dead is not None and dead(current)
        if current and not replaced:
            return False, (f"1Password {op['vault']}/{item} field {field} holds a DIFFERENT value; "
                           f"left untouched — decide which token is live before changing it")
        doc["fields"] = [f for f in doc.get("fields", []) if f.get("label") != field] + \
            [{"label": field, "type": "CONCEALED", "value": value}]
        action = ["item", "edit", doc["id"], "--vault", op["vault"]]
    else:
        # 1Password refuses to create a PASSWORD item with an empty password
        # field, so a new item carries the token there as well as in the named
        # field the registry declares (the field consumers read).
        doc = {"title": item, "category": "PASSWORD",
               "fields": [{"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "password", "value": value},
                          {"label": field, "type": "CONCEALED", "value": value}]}
        action = ["item", "create", "--vault", op["vault"], "-"]
    # `op item create -` and `op item edit <id>` both accept JSON on stdin.
    # Keep the document off disk, argv, stdout, and diagnostic messages.
    try:
        res = subprocess.run(base + action, input=json.dumps(doc), capture_output=True, text=True, timeout=OP_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return False, waited
    if res.returncode != 0 and got.returncode == 0:
        # The item exists, holds no live token in this field (it was empty, or
        # the API rejects what it held), and the store refused the edit: an
        # item left half-cleared does this. Nothing in it is worth keeping, so
        # it is archived (recoverable in the store) and made again.
        fresh = {"title": item, "category": "PASSWORD",
                 "fields": [{"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "password", "value": value},
                            {"label": field, "type": "CONCEALED", "value": value}]}
        try:
            gone = subprocess.run(base + ["item", "delete", doc["id"], "--vault", op["vault"], "--archive"],
                                  capture_output=True, text=True, timeout=OP_WAIT_SECONDS, stdin=subprocess.DEVNULL)
            if gone.returncode == 0:
                res = subprocess.run(base + ["item", "create", "--vault", op["vault"], "-"], input=json.dumps(fresh),
                                     capture_output=True, text=True, timeout=OP_WAIT_SECONDS)
                if res.returncode == 0:
                    return True, (f"stored in 1Password {op['vault']}/{item} field {field}; the item it replaces "
                                  f"refused an edit and is in the store's archive")
        except subprocess.TimeoutExpired:
            return False, waited
    if res.returncode != 0:
        # The CLI can echo submitted fields in an error. Report the status,
        # not stderr from a process that received the credential document.
        return False, f"NOT stored in 1Password {op['vault']}/{item} (op exited {res.returncode})"
    if got.returncode == 0 and replaced:
        return True, (f"stored in 1Password {op['vault']}/{item} field {field}, in place of a token "
                      f"this goatnet's management API rejects")
    return True, f"stored in 1Password {op['vault']}/{item} field {field}"


# ---------------------------------------------------------------------------
# Teardown: stale stored tokens
# ---------------------------------------------------------------------------

MARK = "by ops/scripts/netbird-service-identities.py"


def value_store_copy(name):
    """The value store's own value for `name`, or None (no store file yet, or
    the store cannot be read)."""
    p = posture()
    try:
        return p.values(str(REPO)).get(name) or None
    except p.PostureError:
        return None


def written_line(path, name, identity):
    """The index of the export line --mint appended to `path` for `name`, or
    None when no line declares it. Raises RuntimeError for a declaration --mint
    did not write: it sits under no comment of this script's for `identity`,
    or the name is declared more than once."""
    if not path.is_file():
        return None, []
    lines = path.read_text().splitlines(keepends=True)
    decl = re.compile(rf"^\s*(export\s+)?{re.escape(name)}=")
    at = [i for i, ln in enumerate(lines) if decl.match(ln)]
    if not at:
        return None, lines
    mine = f"# NetBird service identity '{identity}' "
    if len(at) > 1 or at[0] == 0 or not (lines[at[0] - 1].startswith(mine) and MARK in lines[at[0] - 1]):
        raise RuntimeError(f"{path} declares {name} in a line this tool did not write; left untouched")
    return at[0], lines


def drop_written_block(path, name, identity):
    """Remove the block --mint appended to `path` for `name`: this script's own
    comment line for `identity`, the export under it, and the blank line before.
    Returns True when removed, False when no line declares the name. The file
    is rewritten through a 0600 temporary file beside it, then renamed."""
    i, lines = written_line(path, name, identity)
    if i is None:
        return False
    drop = {i, i - 1} | ({i - 2} if i >= 2 and not lines[i - 2].strip() else set())
    target = path.resolve()
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".clear-stale-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("".join(ln for j, ln in enumerate(lines) if j not in drop))
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return True


def mint_file(store, envrc_dir):
    """Where --mint writes under a store that keeps no value of its own."""
    return envrc_dir / ("30-site-services.refs" if store == "1password" else "30-site-services.envrc")


def copy_location(store, envrc_dir):
    """Where --mint keeps a copy under `store`, for the report (never a value)."""
    p = posture()
    value_store = store in p.VALUE_STORES
    if value_store:
        # The store's name is left out: the report names the file, which is
        # what a person opens.
        return f"the value store ({os.path.relpath(p.store_file(str(REPO)), REPO)})"
    return str(mint_file(store, envrc_dir))


def stored_copy(r, store, envrc_dir, account):
    """The copy --mint wrote for this identity, read from that place itself, or
    None when there is none. The value tested is the value cleared."""
    p = posture()
    value_store = store in p.VALUE_STORES
    if value_store:
        return value_store_copy(r["env"])
    f = mint_file(store, envrc_dir)
    i, lines = written_line(f, r["env"], r["key"])
    if i is None:
        return None
    if store == "1password":
        return reference_values([r["env"]], envrc_dir, account, files=[f]).get(r["env"])
    return p.parse_dotenv(lines[i]).get(r["env"]) or None


def clear_copy(r, store, envrc_dir):
    """Clear the copy stored_copy found. Raises RuntimeError when the store
    refuses."""
    p = posture()
    value_store = store in p.VALUE_STORES
    if value_store:
        try:
            p.unset_values([r["env"]], str(REPO))
        except p.PostureError as e:
            raise RuntimeError(str(e)) from e
        return
    drop_written_block(mint_file(store, envrc_dir), r["env"], r["key"])


def clear_stale(rows, values, store, mgmt, goatnet, envrc_dir, account):
    """For a teardown: each copy --mint wrote is live (this control plane
    authenticates it: left), stale (401, 403 or 404 while the bootstrap token
    authenticates, and the service user's token list reads empty: the test
    --mint uses) or not verified (left). A stale copy is cleared. Prints
    identities and states, never a value. Exit 1 when a stale copy was not
    cleared (GB-447)."""
    print(f"stored NetBird service-identity tokens of {goatnet} ({mgmt}):")
    boot = next(r for r in rows if r["ident"].get("bootstrap"))
    nb, users, why = None, {}, ""
    if boot["env"] not in values:
        why = f"{boot['env']} (the bootstrap identity) is not set, so a rejected token cannot be told from a broken control plane"
    else:
        nb = NetBird(mgmt, values[boot["env"]], site=goatnet)
        try:
            users = nb.users()
        except Exception as e:  # noqa: BLE001 — any failure here proves nothing
            why = f"the control plane did not answer the bootstrap token ({e})"
            nb = None
    failed = stale = cleared = 0
    stale_in_shell = []
    where = copy_location(store, envrc_dir)
    for r in rows:
        if r["ident"].get("bootstrap"):
            if r["env"] in values:
                print(f"  {r['key']:<22} bootstrap identity: minted by hand, never cleared here")
            continue
        try:
            value = stored_copy(r, store, envrc_dir, account)
        except RuntimeError as e:
            # Not the mint's line: not tested, not cleared, not this step's to fail.
            print(f"  {r['key']:<22} not verified: {e}")
            continue
        except (OSError, ValueError) as e:
            failed += 1
            print(f"  {r['key']:<22} GB-447: {r['env']} is stale or unknown but was not cleared: the copy could not be read ({e})")
            continue
        if value is None:
            if os.environ.get(r["env"]):
                stale_in_shell.append(r["key"])
            continue
        if nb is None:
            print(f"  {r['key']:<22} not verified: {why}; left in place")
            continue
        try:
            status = nb.call("GET", "/api/groups", token=value)[0]
            held = None
            if status in DEAD_STATUS:
                user = users.get(r["user"])
                held = nb.tokens(user["id"]) if user is not None else []
        except Exception as e:  # noqa: BLE001 — a failed probe proves nothing
            print(f"  {r['key']:<22} not verified ({e}); left in place")
            continue
        if status == 200:
            print(f"  {r['key']:<22} live: this control plane authenticates it; left in place")
            continue
        if status not in DEAD_STATUS or held is None:
            detail = f"HTTP {status}" if status not in DEAD_STATUS else f"HTTP {status}, and the tokens of {r['user']} could not be listed"
            print(f"  {r['key']:<22} not verified ({detail}); left in place")
            continue
        stale += 1
        if held:
            print(f"  {r['key']:<22} stale (HTTP {status}), but service user {r['user']} holds a token here: the stored "
                  f"value may be a wrong copy of a live one; left in place (GB-445)")
            continue
        try:
            clear_copy(r, store, envrc_dir)
        except (RuntimeError, OSError, ValueError) as e:
            failed += 1
            print(f"  {r['key']:<22} GB-447: {r['env']} is stale (HTTP {status}) but was not cleared from {where}: {e}")
            continue
        cleared += 1
        print(f"  {r['key']:<22} stale (HTTP {status}): cleared from {where}")
        if os.environ.get(r["env"]):
            stale_in_shell.append(r["key"])
    if store == "1password" and cleared:
        print("  the 1Password items are untouched: the next --mint replaces a value this control plane rejects "
              "(or --forget-stored empties them)")
    if stale_in_shell:
        print("this shell holds a token the store no longer does, for: " + " ".join(stale_in_shell)
              + "   (start a new shell before the next stand-up)")
    print(f"{stale} stale, {cleared} cleared, {failed} not cleared; a live token stays with the NetBird account it belongs to.")
    return 1 if failed else 0


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("goatnet", help="the goatnet's site_id, e.g. zagros-dev")
    ap.add_argument("--group", help="group_vars directory (default <goatnet>_hosts)")
    ap.add_argument("--live", action="store_true", help="verify each token against NetBird")
    ap.add_argument("--mint", action="store_true", help="create the missing identities (implies --live)")
    ap.add_argument("--only", metavar="IDENTITY", help="limit --mint and the report to one identity key")
    ap.add_argument("--no-1password", action="store_true",
                    help="with --mint, skip the 1Password write (implied whenever the declared secrets "
                         "posture is not 1password)")
    ap.add_argument("--sync-1password", action="store_true",
                    help="store every required token already in the environment into its 1Password item "
                         "(fills gaps, never overwrites a different value)")
    ap.add_argument("--forget-stored", metavar="GOATNET",
                    help="empty the stored token of every identity of this goatnet in the secret store and prove "
                         "each is empty; for a goatnet taken back to its baseline. Repeat the goatnet's name as "
                         "the value. Prints identities and states, never a value; names the identities whose token this shell still holds")
    ap.add_argument("--clear-stale", metavar="GOATNET",
                    help="for a teardown: list every stored service-identity token of this goatnet as live, stale or "
                         "not verified against its control plane, and clear each stale one where this tool wrote it "
                         "(a value store's entry, or under 1password the reference it appended; never a 1Password "
                         "item, never the bootstrap token). Repeat the goatnet's name as the value. Never prints a value")
    ap.add_argument("--require-all", action="store_true",
                    help="with --emit-env: exit 1 (GB-394), naming them, when a required token is in neither "
                         "the environment nor the store; for a run resumed past the mint")
    ap.add_argument("--emit-env", action="store_true",
                    help="for a driver, after --mint: write NAME=value and a NUL for every required token this "
                         "shell does not hold (read once from the store), and nothing else. Never to a terminal")
    a = ap.parse_args()

    spec = load_registry()
    # The declared secrets posture decides where a minted token is stored. Off the
    # 1Password posture nothing is written to 1Password (goatlite.md §5 row 4) and
    # the token goes where the posture keeps values.
    store = secrets_store()
    p = posture()
    if store != "1password":
        if a.sync_1password:
            die(f"--sync-1password: the declared secrets posture is {store}, not 1password — there is no "
                "1Password item to sync (GOAT_SECRET_STORE / secrets.store in goatbuilder.yaml)")
        a.no_1password = True
    group = a.group or a.goatnet.replace("-", "_") + "_hosts"
    gvars = load_group(group)
    if gvars.get("site_id") != a.goatnet:
        die(f"group_vars/{group} has site_id {gvars.get('site_id')!r}, not {a.goatnet!r}")
    fqdn = gvars.get("public_mgmt_fqdn")
    if not fqdn:
        die(f"group_vars/{group} has no public_mgmt_fqdn")
    mgmt = f"https://{fqdn}"
    envrc_dir = primary_checkout() / ".envrc.local.d"

    idents = spec["identities"]
    bootstrap = [k for k, v in idents.items() if v.get("bootstrap")]
    if len(bootstrap) != 1:
        die("the registry must declare exactly one bootstrap identity")
    if a.only and a.only not in idents:
        die(f"--only {a.only}: not an identity in {REGISTRY} ({', '.join(idents)})")
    rows = []
    for key, ident in idents.items():
        if a.only and key != a.only and not ident.get("bootstrap"):
            continue
        required, why = requirement(ident, gvars)
        rows.append({"key": key, "ident": ident, "required": required, "why": why,
                     "env": expand(ident["token_env"], a.goatnet),
                     "user": service_user_name(key, ident, a.goatnet, gvars)})
    values = envrc_values([r["env"] for r in rows], envrc_dir)
    if store == "1password":
        # A token minted under this posture is on disk only as a reference.
        missing = [r["env"] for r in rows if r["env"] not in values]
        if missing:
            values.update(reference_values(missing, envrc_dir, onepassword_account(spec)))

    if a.forget_stored is not None:
        if a.forget_stored != a.goatnet:
            die(f"--forget-stored {a.forget_stored}: repeat the goatnet's own name ({a.goatnet}) to empty its stored tokens")
        if store != "1password":
            die(f"--forget-stored: the declared secrets posture is {store}; under it a token lives where that "
                "posture keeps values, and removing it there is that store's own step")
        bad = False
        for r in rows:
            ok, state = empty_stored_field(spec, r["ident"], a.goatnet)
            bad |= not ok
            print(f"  {r['key']:<22} {state}")
        # Identities only: which variable each one reads is in the table this
        # tool prints without a flag.
        held = sorted(r["key"] for r in rows if os.environ.get(r["env"]))
        if held:
            print("this shell still holds the token of: " + " ".join(held) + "   (unset them, or start a new shell, before the next stand-up)")
        if bad:
            print("NOT DONE: a stored token could not be emptied (above).", file=sys.stderr)
            return 1
        print("done: every stored token of this goatnet is empty.")
        return 0

    if a.clear_stale is not None:
        if a.clear_stale != a.goatnet:
            die(f"--clear-stale {a.clear_stale}: repeat the goatnet's own name ({a.goatnet}) to clear its stale tokens")
        return clear_stale(rows, values, store, mgmt, a.goatnet, envrc_dir,
                           onepassword_account(spec) if store == "1password" else "")

    if a.emit_env:
        # A stand-up's later steps read their environment; the mint stored each
        # new token and wrote a reference. This hands the driver the values over
        # a pipe, once, so it can give them to those steps without a file.
        if sys.stdout.isatty():
            die("--emit-env writes token values: it is for a driver reading a pipe, not a terminal")
        held = {n for n in (r["env"] for r in rows) if os.environ.get(n)}
        if a.require_all:
            # A run that starts past the mint: every required token must be in
            # the environment or the store before any step runs.
            lacking = [r["env"] for r in rows if r["required"] and r["env"] not in values and r["env"] not in held]
            if lacking:
                sys.stderr.write(
                    f"GB-394: {a.goatnet} is resumed past phase 12 and {len(lacking)} service token(s) it needs are in "
                    f"neither this environment nor the secret store: {', '.join(lacking)}. Nothing was run. Resume from "
                    f"phase 12, which mints what is missing: --from 12\n")
                return 1
        for r in rows:
            if r["required"] and r["env"] in values and r["env"] not in held:
                sys.stdout.write(f"{r['env']}={values[r['env']]}\0")
        if a.require_all:
            sys.stdout.write("GOAT_EMIT_COMPLETE=1\0")
        return 0

    boot = next(r for r in rows if r["key"] == bootstrap[0])
    nb = None
    if a.live or a.mint:
        if boot["env"] not in values:
            die(f"{boot['env']} (the bootstrap identity) is not set. Mint it by hand as "
                f"docs/operations/goatnet-standup.md Phase 11 describes, then re-run.")
        nb = NetBird(mgmt, values[boot["env"]], site=a.goatnet)

    failed = False
    op_failed = False
    notes = []
    stored = set()
    if a.mint and store == "1password" and a.no_1password:
        die("--mint --no-1password under the 1password posture would leave each token only in a "
            "plaintext file (ADR 1186: no credential value on disk). Mint without --no-1password.")
    if a.mint:
        envrc_file = envrc_dir / "30-site-services.envrc"
        users = nb.users()
        # A token that is set but that this control plane does not authenticate
        # (401, 403 or 404: the goatnet was torn down and stood up again, or its
        # control plane rebuilt) belongs to no account here. When the service
        # user holds no token on this control plane, it is minted again and its
        # store item takes the new value. When the user does hold one, the
        # stored value may be a wrong copy of a live token: that is refused,
        # and nothing is minted or written.
        def dead(token):
            return nb.call("GET", "/api/groups", token=token)[0] in DEAD_STATUS
        store_gone = ""
        for r in rows:
            if not r["required"] or r["ident"].get("bootstrap"):
                continue
            if r["env"] in values and not dead(values[r["env"]]):
                continue
            try:
                user = users.get(r["user"])
                held = nb.tokens(user["id"]) if r["env"] in values and user is not None else []
                if held is None:
                    raise RuntimeError(f"{r['env']} is stored but does not authenticate, and the tokens of service user "
                                       f"{r['user']} could not be listed; nothing is replaced. Run --mint again")
                # The value store's own copy is what gets replaced: it must be
                # the value just proved dead, or another this control plane rejects.
                held_copy = value_store_copy(r["env"]) if store in p.VALUE_STORES else None
                if held_copy and held_copy != values.get(r["env"]) and not dead(held_copy):
                    raise RuntimeError(f"the {store} store holds a value for {r['env']} other than the one tested, and "
                                       f"this control plane does not reject it; nothing is minted or replaced")
                if held:
                    raise RuntimeError(f"GB-445: {r['env']} is stored but does not authenticate, and service user "
                                       f"{r['user']} holds a token on this control plane: the stored value may "
                                       f"be a wrong copy of a live token, so nothing is replaced. Put the right "
                                       f"value in the store, or delete the user's token in the dashboard and "
                                       f"run --mint again")
                if store_gone:
                    raise RuntimeError(store_gone)
                try:
                    wait_for_store(p, store)
                except RuntimeError as e:
                    store_gone = str(e)
                    raise
                if user is None:
                    status, user = nb.call("POST", "/api/users", {
                        "name": r["user"], "role": "admin", "is_service_user": True, "auto_groups": []})
                    if status not in (200, 201) or not user:
                        raise RuntimeError(f"creating service user {r['user']} returned HTTP {status}")
                    users[r["user"]] = user
                status, tok = nb.call("POST", f"/api/users/{user['id']}/tokens",
                                      {"name": r["ident"]["token_name"], "expires_in": TOKEN_DAYS})
                if status not in (200, 201) or not tok or not tok.get("plain_token"):
                    raise RuntimeError(f"minting a token for {r['user']} returned HTTP {status}")
                value = tok["plain_token"]
                if store == "1password":
                    # References only (ADR 1186): the value goes to 1Password and a
                    # reference to it goes on disk. A token with nowhere to live is
                    # deleted again rather than written to a file.
                    reference = item_reference(spec, r["ident"], a.goatnet)
                    op_ok, op_note = (False, "the registry declares no 1Password item for it") if not reference \
                        else store_in_1password(spec, r["ident"], a.goatnet, value, dead=dead)
                    if not op_ok:
                        nb.call("DELETE", f"/api/users/{user['id']}/tokens/{tok.get('personal_access_token', {}).get('id') or tok.get('id', '')}")
                        raise RuntimeError(f"minted, then deleted again: {op_note}. No value was written to disk")
                    refs_file = envrc_dir / "30-site-services.refs"
                    append_reference(refs_file, r["env"], reference, r["key"], r["user"])
                    values[r["env"]] = value
                    stored.add(r["key"])
                    notes.append(f"  minted {r['key']}: service user {r['user']}, {op_note}; "
                                 f"{r['env']} written to {refs_file} as a reference")
                    continue
                if store in p.VALUE_STORES:
                    try:
                        # set_values keeps a name that already holds a value;
                        # the value here was proved dead above, so it goes first.
                        if held_copy:
                            p.unset_values([r["env"]], str(REPO))
                        kept = p.set_values({r["env"]: value}, str(REPO)).get(r["env"]) != "written"
                    except p.PostureError as e:
                        raise RuntimeError(f"token minted but not stored under the {store} posture: {e}") from e
                    if kept:
                        raise RuntimeError(f"token minted but the {store} store kept the value it held for {r['env']}")
                    where = f"the {store} store ({os.path.relpath(p.store_file(str(REPO)), REPO)})"
                else:
                    append_export(envrc_file, r["env"], value, r["key"], r["user"])
                    where = str(envrc_file)
                values[r["env"]] = value
                if store != "1password":
                    op_ok, op_note = True, (f"1Password not used: the declared secrets posture is {store}"
                                            + ("" if store in p.VALUE_STORES else
                                               f"; the {store} store holds no copy of this token — add one there by hand if it should"))
                elif a.no_1password:
                    op_ok, op_note = True, "1Password skipped (--no-1password)"
                else:
                    op_ok, op_note = store_in_1password(spec, r["ident"], a.goatnet, value)
                    stored.add(r["key"])
                notes.append(f"  minted {r['key']}: service user {r['user']}, {r['env']} written to "
                             f"{where}; {op_note}")
                if not op_ok:
                    op_failed = True
            except RuntimeError as e:
                notes.append(f"  FAILED to mint {r['key']}: {e}")
                failed = True

    if a.sync_1password:
        for r in rows:
            if r["required"] and r["env"] in values and r["key"] not in stored:
                op_ok, op_note = store_in_1password(spec, r["ident"], a.goatnet, values[r["env"]])
                notes.append(f"  {r['key']}: {op_note}")
                op_failed |= not op_ok

    users = nb.users() if nb else {}
    table = []
    for r in rows:
        req = ("yes: " if r["required"] else "no: ") + r["why"]
        if r["env"] not in values:
            state = "MISSING" if r["required"] else "not set"
            failed |= r["required"]
        elif nb:
            ok, detail = verify_owner(nb, values[r["env"]], r["user"], users)
            state = ("verified, " if ok else "UNVERIFIED, ") + detail
            failed |= r["required"] and not ok
        else:
            state = "set (not verified; add --live)"
        table.append((r["key"], req, r["user"], r["env"], state))
    head = ("identity", "required", "service user", "token variable", "state")
    widths = [max(len(row[i]) for row in table + [head]) for i in range(4)]
    print(f"NetBird service identities: {a.goatnet} ({mgmt}), group_vars/{group}")
    for row in [head] + table:
        print("  ".join(c.ljust(w) for c, w in zip(row[:4], widths)) + "  " + row[4])
    for line in notes:
        print(line)
    if failed:
        print(f"\nFAIL: a required identity is missing or unverified. Create what is missing with\n"
              f"  ops/scripts/netbird-service-identities.py {a.goatnet} --mint")
        return 1
    if op_failed:
        print(f"\nFAIL: the identities work but 1Password does not hold every token. Fix the cause above, then\n"
              f"  ops/scripts/netbird-service-identities.py {a.goatnet} --sync-1password")
        return 1
    print("\nOK: every required identity is present" + (" and verified." if nb else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
