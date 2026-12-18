#!/usr/bin/env python3
"""Mark the email address verified on identities the console minted by hand.

Kratos v1.3.1 verifies an address only when a SELF-SERVICE recovery code is
redeemed. The admin-minted welcome link the id-console issues never does, so
an identity created through the console's user-create or invite-accept path
carries `verifiable_addresses[].verified: false` for life, and every OIDC
relying party that checks `email_verified` (oauth2-proxy by default)
refuses it. The onboarding playbook and the site
bootstrap import the address verified at create time; the console now does
too. This script closes the gap for identities minted before that fix.

Runs ON the mgmt host (Kratos admin API on 127.0.0.1:4434 by default).
Stdlib only, no pip installs on the Thor. Dry-run by default; --apply writes.

Selection needs two things of an identity, and marks nothing without both.

1. An enrolled first-factor credential: a password hash or a passwordless
   WebAuthn key, both with a login identifier. Empty credential placeholders,
   second-factor-only keys and password-migration hooks alone do not qualify.
   --all drops this requirement, on the operator's say-so. It never drops the
   second.

2. A record, for that identity id, of who supplied the address it holds now.
   An enrolled credential says the welcome link was used; it says nothing
   about the mailbox, because the console's INVITE-ACCEPT page shows the link
   on screen to whoever holds the invite, and on an invite minted without an
   address that person typed the address too. Two records count:

   --audit FILE      the console's audit trail (AUDIT_FILE_PATH, JSON lines).
                     A `create_identity` event from the user-create form, or
                     from an invite whose address the admin bound at mint,
                     says an admin supplied the address. One from an invite
                     with no bound address says the holder typed it: that
                     identity is never marked from the audit trail.
   --confirmed FILE  identities whose address the operator has confirmed with
                     the person, one `<identity id> <address>` per line (`#`
                     starts a comment). This is the only way to mark a typed
                     address, and the way to mark an identity the audit trail
                     does not hold (the onboarding playbook's, or one older
                     than the file).

   A record counts only while the identity still holds the address the record
   names. An identity with no record is reported and left unverified. --apply
   with neither file refuses and writes nothing. A line that cannot be read in
   either file, or a --confirmed identity Kratos does not hold, refuses before
   anything is written.

--skip EMAIL leaves an identity alone whatever its record says. --only EMAIL
limits the run to one identity for a trial. Every mark prints the identity id,
so the output of an --apply run is the list of what it changed.

Examples:
  python3 backfill-verified-addresses.py --verify          # counts, exit 1 if any unverified
  python3 backfill-verified-addresses.py --audit audit.jsonl                 # dry-run: show planned changes
  python3 backfill-verified-addresses.py --audit audit.jsonl --only a@b.test --apply   # trial on one identity
  python3 backfill-verified-addresses.py --audit audit.jsonl --skip c@d.test --apply   # leave one login alone
  python3 backfill-verified-addresses.py --audit audit.jsonl --confirmed confirmed.txt --apply
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ory_hub import refuse_unless_hub  # noqa: E402  (ops/identity/ory_hub.py, copied beside it)

DEFAULT_ADMIN = "http://127.0.0.1:4434"
PAGE_SIZE = 500
FIRST_FACTORS = ("password", "webauthn")
# Who supplied an identity's address, as a provenance record says.
ADMIN = "admin"          # an admin: the user-create form, or an invite bound at mint
TYPED = "typed"          # the holder of an invite minted without an address
CONFIRMED = "confirmed"  # the operator, after asking the person


class ProvenanceError(ValueError):
    """A provenance file that cannot be trusted as read; nothing is written."""


def _req(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return (json.loads(raw) if raw else None), dict(resp.headers)


def _next_link(headers):
    """The rel="next" path from Kratos's keyset-paginated Link header, or None."""
    link = headers.get("Link") or headers.get("link") or ""
    for part in link.split(","):
        m = re.search(r"<([^>]+)>\s*;\s*rel=\"?next\"?", part)
        if m:
            return m.group(1)
    return None


def enrolled_first_factors(credentials):
    """Reduce Kratos credential configs to enrolled first-factor type names.

    Kratos v1.3.1 initializes WebAuthn placeholders before any key is enrolled.
    Its first-factor counter requires a passwordless key and a login identifier;
    a second-factor-only key cannot establish a usable first factor. Password
    migration hooks are excluded: they can permit login without an enrolled hash.
    No hashes, identifiers or key material survive this reduction.
    """
    if not isinstance(credentials, dict):
        return []
    enrolled = []
    for kind in FIRST_FACTORS:
        entry = credentials.get(kind)
        if not isinstance(entry, dict) or entry.get("type") != kind:
            continue
        identifiers = entry.get("identifiers")
        if not isinstance(identifiers, list) or not any(
            isinstance(value, str) and value.strip() for value in identifiers
        ):
            continue
        config = entry.get("config")
        if not isinstance(config, dict):
            continue
        if kind == "password":
            hashed = config.get("hashed_password")
            if isinstance(hashed, str) and hashed.strip():
                enrolled.append(kind)
        else:
            keys = config.get("credentials")
            if isinstance(keys, list) and any(
                isinstance(key, dict) and key.get("is_passwordless") is True for key in keys
            ):
                enrolled.append(kind)
    return enrolled


def list_identities(admin):
    """Every identity, retaining only enrolled first-factor credential types.

    include_credential makes Kratos return the credential config too, and for
    password that config carries the hash. Evaluate enrollment before discarding
    the configs; the returned identities retain only nonsecret type names.
    """
    out = []
    query = "&".join(f"include_credential={c}" for c in FIRST_FACTORS)
    url = f"{admin}/admin/identities?page_size={PAGE_SIZE}&{query}"
    seen_tokens = set()
    while url:
        batch, headers = _req("GET", url)
        for identity in batch or []:
            identity["credentials"] = enrolled_first_factors(identity.get("credentials"))
            out.append(identity)
        nxt = _next_link(headers)
        if not nxt:
            break
        url = urllib.parse.urljoin(admin, nxt)
        tok = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("page_token", [""])[0]
        if tok in seen_tokens or not batch or len(batch) < PAGE_SIZE:
            break
        seen_tokens.add(tok)
    return out


def email_address_index(identity):
    """The index of the identity's email verifiable address, or None."""
    email = str((identity.get("traits") or {}).get("email") or "").strip().lower()
    addresses = identity.get("verifiable_addresses") or []
    for index, address in enumerate(addresses):
        if address.get("via") == "email" and str(address.get("value", "")).lower() == email:
            return index
    for index, address in enumerate(addresses):
        if address.get("via") == "email":
            return index
    return None


def has_first_factor(identity):
    # list_identities has reduced configs to enrolled types, not mere map keys.
    return any(kind in FIRST_FACTORS for kind in identity.get("credentials") or [])


def read_audit(paths):
    """Identity id -> {"source": ADMIN or TYPED, "email"} from console audit files.

    Only an ok `create_identity` event says who supplied an address. The
    console writes `via: invite` on an invite's, with `email_verified` true
    only when the admin bound the address at mint; the user-create form writes
    no `via`. Anything else is read as typed, and a typed record for an id is
    never replaced by a later one.
    """
    records = {}
    for path in paths:
        with open(path, encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                where = f"{path} line {number}"
                try:
                    event = json.loads(line)
                except ValueError as exc:
                    raise ProvenanceError(f"{where}: not JSON ({exc.__class__.__name__})") from None
                if not isinstance(event, dict):
                    raise ProvenanceError(f"{where}: not an audit event")
                if event.get("action") != "create_identity" or event.get("result") != "ok":
                    continue
                target = event.get("target")
                after = event.get("after")
                identity_id = target.get("identity_id") if isinstance(target, dict) else None
                email = after.get("email") if isinstance(after, dict) else None
                if not (isinstance(identity_id, str) and identity_id.strip()
                        and isinstance(email, str) and email.strip()):
                    raise ProvenanceError(f"{where}: a create_identity event without an identity id and address")
                bound = after.get("via") == "invite" and after.get("email_verified") is True
                source = ADMIN if "via" not in after or bound else TYPED
                identity_id = identity_id.strip()
                if records.get(identity_id, {}).get("source") == TYPED:
                    continue
                records[identity_id] = {"source": source, "email": email.strip().lower()}
    return records


def read_confirmed(paths):
    """Identity id -> {"source": CONFIRMED, "email"} from the operator's files."""
    records = {}
    for path in paths:
        with open(path, encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                fields = line.split("#", 1)[0].split()
                if not fields:
                    continue
                where = f"{path} line {number}"
                if len(fields) != 2 or "@" not in fields[1] or "@" in fields[0]:
                    raise ProvenanceError(f"{where}: want `<identity id> <address>`")
                identity_id, email = fields[0], fields[1].lower()
                if records.get(identity_id, {"email": email})["email"] != email:
                    raise ProvenanceError(f"{where}: identity {identity_id} is listed with two addresses")
                records[identity_id] = {"source": CONFIRMED, "email": email}
    return records


def unproven(identity_id, address, provenance):
    """Why the record for this identity does not cover this address, or None."""
    record = (provenance or {}).get(identity_id)
    if record is None:
        return "no record of who supplied this address (--audit), and not in --confirmed"
    if record["source"] == TYPED:
        return "typed on an invite with no bound address; confirm it with the person, then list it in --confirmed"
    if record["email"] != address:
        return f"the {record['source']} record names another address than the identity holds now"
    return None


def plan(identities, only=None, mark_all=False, skip=(), provenance=None):
    """Return (actions, skipped). An action marks one address verified.

    provenance maps an identity id to the record of who supplied its address
    (read_audit, overlaid with read_confirmed). An identity is marked only
    when its record covers the address it holds now; with none it is skipped
    with `unproven` set. skip names addresses the operator has ruled out,
    case-insensitively. A skipped identity is reported, never silently dropped.
    """
    actions, skipped = [], []
    wanted = only.strip().lower() if only else None
    ruled_out = {address.strip().lower() for address in skip if address.strip()}
    for identity in identities:
        email = str((identity.get("traits") or {}).get("email") or "").strip().lower()
        ident = {"id": identity.get("id"), "email": email or "?"}
        if wanted and email != wanted:
            continue
        index = email_address_index(identity)
        if index is None:
            skipped.append({**ident, "why": "no email verifiable address on the identity"})
            continue
        address = identity["verifiable_addresses"][index]
        if address.get("verified"):
            skipped.append({**ident, "why": "already verified"})
            continue
        if email in ruled_out:
            skipped.append({**ident, "why": "--skip: the welcome link was not mailed to this address"})
            continue
        if not mark_all and not has_first_factor(identity):
            skipped.append(
                {**ident, "why": "no enrolled first-factor credential; welcome link not redeemed (use --all)"}
            )
            continue
        why = unproven(identity.get("id"), str(address.get("value", "")).strip().lower(), provenance)
        if why:
            skipped.append({**ident, "why": why, "unproven": True})
            continue
        actions.append({
            **ident, "index": index, "credentials": identity.get("credentials") or [],
            "source": provenance[identity.get("id")]["source"],
        })
    return actions, skipped


def patch_verified(admin, action):
    """JSON Patch the one address. Kratos forbids patching /credentials and
    /id; verifiable_addresses is patchable and survives the schema pass
    because the value still matches the email trait."""
    base = f"/verifiable_addresses/{action['index']}"
    body = [
        {"op": "replace", "path": f"{base}/verified", "value": True},
        {"op": "replace", "path": f"{base}/status", "value": "completed"},
    ]
    url = f"{admin}/admin/identities/{urllib.parse.quote(action['id'])}"
    result, _ = _req("PATCH", url, body)
    return result


def read_back(admin, identity_id):
    result, _ = _req("GET", f"{admin}/admin/identities/{urllib.parse.quote(identity_id)}")
    index = email_address_index(result)
    return bool(index is not None and result["verifiable_addresses"][index].get("verified"))


def verify(identities):
    unverified = []
    for identity in identities:
        index = email_address_index(identity)
        if index is None or not identity["verifiable_addresses"][index].get("verified"):
            unverified.append(str((identity.get("traits") or {}).get("email") or identity.get("id")))
    return unverified


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--admin", default=DEFAULT_ADMIN, help="Kratos admin base URL")
    parser.add_argument("--apply", action="store_true", help="write; the default is a dry run")
    parser.add_argument("--all", dest="mark_all", action="store_true", help="also identities with no credential yet")
    parser.add_argument("--only", help="limit to one identity by email (a trial run)")
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        metavar="EMAIL",
        help="leave this identity alone (repeatable), whatever its record says",
    )
    parser.add_argument(
        "--audit", action="append", default=[], metavar="FILE",
        help="the console's audit trail, JSON lines (repeatable): says which addresses an admin supplied",
    )
    parser.add_argument(
        "--confirmed", action="append", default=[], metavar="FILE",
        help="`<identity id> <address>` lines (repeatable): addresses confirmed with the person",
    )
    parser.add_argument("--verify", action="store_true", help="report counts; exit 1 if any address is unverified")
    args = parser.parse_args(argv)
    # Class 5 (inventory K8): --apply writes only at the hub, as this site's own
    # record says, checked before anything is read or written.
    if args.apply:
        refused = refuse_unless_hub("backfill-verified-addresses")
        if refused:
            return refused

    try:
        provenance = {**read_audit(args.audit), **read_confirmed(args.confirmed)}
    except (ProvenanceError, OSError) as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 2

    try:
        identities = list_identities(args.admin)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"kratos admin unreachable at {args.admin}: {exc}", file=sys.stderr)
        return 2

    if args.verify:
        unverified = verify(identities)
        print(f"{len(identities)} identities; {len(unverified)} with an unverified email address")
        for email in unverified:
            print(f"  unverified  {email}")
        return 1 if unverified else 0

    held = {identity.get("id") for identity in identities}
    strangers = sorted(
        identity_id for identity_id, record in provenance.items()
        if record["source"] == CONFIRMED and identity_id not in held
    )
    if strangers:
        print(f"refused, nothing written: --confirmed lists {len(strangers)} identity id(s) Kratos does not hold: "
              f"{' '.join(strangers)}", file=sys.stderr)
        return 2

    actions, skipped = plan(
        identities, only=args.only, mark_all=args.mark_all, skip=args.skip, provenance=provenance
    )
    for row in skipped:
        print(f"skip   {row['email']:<44} {row['why']}")
    for action in actions:
        state = "mark" if args.apply else "would mark"
        print(f"{state:<6} {action['email']:<44} id {action['id']} address from {action['source']} "
              f"credentials {','.join(action['credentials']) or '-'}")
    left = sum(1 for row in skipped if row.get("unproven"))
    if args.apply and not (args.audit or args.confirmed):
        print(f"refused, nothing written: --apply needs --audit or --confirmed. {left} unverified address(es) "
              "have no record of who supplied them, and an enrolled credential does not prove the mailbox. "
              "Give the console's audit trail with --audit FILE, and list each address confirmed with its "
              "person in --confirmed FILE as `<identity id> <address>`.", file=sys.stderr)
        return 2
    if not args.apply:
        print(f"{len(actions)} to mark, {len(skipped)} skipped ({left} with no record that covers the address); "
              "dry run, nothing written")
        return 0

    failures = 0
    for action in actions:
        try:
            patch_verified(args.admin, action)
            ok = read_back(args.admin, action["id"])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"error  {action['email']:<44} {exc}", file=sys.stderr)
            failures += 1
            continue
        if not ok:
            print(f"error  {action['email']:<44} patched but reads back unverified", file=sys.stderr)
            failures += 1
    print(f"{len(actions) - failures} marked, {failures} failed, {len(skipped)} skipped "
          f"({left} with no record that covers the address)")
    return 2 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
