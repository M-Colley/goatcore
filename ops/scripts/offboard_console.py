#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The id console's departures register, as the finish step reads and reports
it (ADR 1272 section 6, the split executor).

A click on Offboard in a goatnet's id console queues the cut its runner can
make with that goatnet's own credentials. The finish step is the rest: an
admin runs `ops/scripts/offboard.sh <handle> --finish` on their own computer,
with their own logins. That run reads the departure from each goatnet's
console, so it carries the reason and day the console recorded, and reports
its outcome back, so the console's register shows one departure from the
click to the end.

The console is reached the way the `goat` CLI reaches it: the operator
profile of context `<goatnet>-op` under GOAT_PROFILE_DIR (default ~/.goat)
names `onboard_endpoint` in profile.toml, and `portal.token` holds the
operator key. Nothing here stores, prints or copies the key.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

TIMEOUT = 20


class ConsoleError(RuntimeError):
    pass


def profile_dir(goatnet: str) -> Path:
    base = Path(os.environ.get("GOAT_PROFILE_DIR") or Path.home() / ".goat")
    return base / "contexts" / f"{goatnet}-op"


def endpoint(goatnet: str) -> tuple[str, str]:
    """The console's base URL and the operator key for one goatnet."""
    folder = profile_dir(goatnet)
    try:
        text = (folder / "profile.toml").read_text(encoding="utf-8")
    except OSError as exc:
        raise ConsoleError(f"{goatnet}: no operator profile at {folder}: {exc.strerror}") from exc
    match = re.search(r'^\s*onboard_endpoint\s*=\s*"([^"\s]+)"', text, re.M)
    if not match:
        raise ConsoleError(f"{goatnet}: {folder}/profile.toml names no onboard_endpoint")
    try:
        key = (folder / "portal.token").read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConsoleError(f"{goatnet}: no operator key in {folder}/portal.token") from exc
    if not key:
        raise ConsoleError(f"{goatnet}: {folder}/portal.token is empty")
    return match.group(1).rstrip("/"), key


def call(goatnet: str, method: str, path: str, body: dict | None = None) -> dict:
    base, key = endpoint(goatnet)
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method,
                      headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                               **({"Content-Type": "application/json"} if data else {})})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - operator-declared URL
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read() or b"{}").get("message") or exc.reason
        except (ValueError, AttributeError):
            detail = exc.reason
        raise ConsoleError(f"{goatnet} console {method} {path}: HTTP {exc.code}: {detail}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise ConsoleError(f"{goatnet} console {method} {path}: {exc}") from exc


def departures(goatnet: str, handle: str) -> list[dict]:
    """This person's departures on one goatnet's console, newest first."""
    value = call(goatnet, "GET", "/api/onboard/departures?handle=" + quote(handle))
    rows = value.get("departures")
    if not isinstance(rows, list):
        raise ConsoleError(f"{goatnet} console: the departures answer holds no list")
    return [row for row in rows if isinstance(row, dict) and row.get("handle") == handle]


def prepare_github(goatnet: str, proposal_id: str) -> tuple[list[dict], str]:
    value = call(goatnet, "POST", f"/api/onboard/proposals/{quote(proposal_id, safe='')}/offboard-github-prepare")
    bindings, receipt = value.get("bindings"), value.get("receipt")
    if not isinstance(bindings, list) or not isinstance(receipt, str) or not receipt:
        raise ConsoleError(f"{goatnet} console: invalid GitHub cleanup preparation")
    return bindings, receipt


def report(goatnet: str, proposal_id: str, outcome: str, summary: str, github_receipt="") -> None:
    call(goatnet, "POST", f"/api/onboard/proposals/{quote(proposal_id)}/offboard-finish",
         {"outcome": outcome, "summary": summary[:500], "github_receipt": github_receipt})
