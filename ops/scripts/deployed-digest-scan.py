#!/usr/bin/env python3
"""Scan the image digests each goatnet actually runs, and report; never block.

The deployed set comes from `goatbuilder survey --all -o json`, which reads
every goatnet's hosts without changing them:

  - goatnets[].rows[].running: each host's newest deploy-ledger row per
    component (goatbuilder's record of what it deployed);
  - goatnets[].hosts[<host>].containers[].repo_digests: the registry digests
    of every container's image, running or stopped.

A goatnet's scan set is the union of both, keyed by sha256 digest, so a host
that drifted from the declared pins is scanned at the digest it is really on.
Each digest is scanned once with Trivy, however many goatnets run it, using
the report reader, accepted-risk list and unpullable classifier of
ops/scripts/trivy-scan.py.

Findings are reported and exit 0. Exit 1 when a scan errors, a report cannot
be read or the report cannot be written ("an error is not a clean scan"), when
the registry refuses the credential ("unauthorized"), or when no digest could
be pulled at all: an expired credential would otherwise make every digest
"not pullable" and the run look clean.
Exit 2 when no goatnet could be read. A goatnet whose read failed is listed
as not scanned, never as clean.

The report names goatnets, so it is written only to the private --out
directory (mode 0700) and never to CI logs. The one summary line on stdout
carries counts only.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_TRIVY_SCAN = Path(__file__).resolve().with_name("trivy-scan.py")
_SPEC = importlib.util.spec_from_file_location("trivy_scan", _TRIVY_SCAN)
trivy_scan = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trivy_scan)

SCHEMA = "goat.deployed-digest-scan/v1"
SEVERITIES = trivy_scan.SEVERITIES
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
# goatbuilder survey exits 3 when it reports drift or unknown machines; its
# JSON is complete in that case too.
SURVEY_OK_EXITS = (0, 3)
DEFAULT_STALE_HOURS = 48
# trivy-scan.py counts "unauthorized:" as not pullable, since its CI pulls are
# anonymous. Here the machine pulls with a registry credential, so the
# registry refusing it is a credential failure, not an unpublished image.
CREDENTIAL_REMOTE_CODES = ("unauthorized:",)
NOT_PULLED = ("not pullable", "credential error")


def credential_refused(output: str) -> bool:
    return any(
        "remote error:" in line and any(code in line for code in CREDENTIAL_REMOTE_CODES)
        for line in output.lower().splitlines()
    )


def scan_ref(ref: str) -> tuple[str, str] | None:
    """`registry/org/name:tag@sha256:…` → (digest, `registry/org/name@sha256:…`).

    A ref without a sha256 digest (a release tag, an empty ledger cell) is not
    an image this scan can address, so it returns None.
    """
    name, sep, digest = ref.strip().rpartition("@")
    if not sep or not DIGEST_RE.fullmatch(digest) or not name:
        return None
    # Drop a tag: a colon after the last slash. A registry port
    # (`host:5000/name`) sits before a slash and is kept.
    last = name.rsplit("/", 1)
    if ":" in last[-1]:
        last[-1] = last[-1].split(":", 1)[0]
    return digest, "/".join(last) + "@" + digest


def collect(survey: dict) -> tuple[list[dict], dict[str, str]]:
    """Per goatnet, the digests it runs; and digest → the ref to scan it by."""
    goatnets: list[dict] = []
    refs: dict[str, str] = {}
    for read in survey.get("goatnets") or []:
        name = str(read.get("goatnet", ""))
        entry = {"goatnet": name, "error": read.get("error"), "images": {}}
        goatnets.append(entry)
        if read.get("error"):
            continue
        images = entry["images"]

        def add(ref: str, component: str, host: str, source: str) -> None:
            parsed = scan_ref(ref)
            if parsed is None:
                return
            digest, by = parsed
            refs.setdefault(digest, by)
            image = images.setdefault(
                digest, {"ref": by, "components": set(), "hosts": set(), "sources": set()}
            )
            image["components"].add(component)
            image["hosts"].add(host)
            image["sources"].add(source)

        for row in read.get("rows") or []:
            add(str(row.get("running") or ""), str(row.get("component", "")), str(row.get("host", "")), "ledger")
        for host, facts in (read.get("hosts") or {}).items():
            for container in (facts or {}).get("containers") or []:
                for ref in container.get("repo_digests") or []:
                    add(str(ref), str(container.get("name", "")), str(host), "container")
    return goatnets, refs


def run_survey(goatbuilder: str, repo_root: Path) -> dict:
    result = subprocess.run(
        [goatbuilder, "survey", "--all", "-o", "json"],
        cwd=repo_root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode not in SURVEY_OK_EXITS:
        raise RuntimeError(
            f"goatbuilder survey exited {result.returncode}: {result.stderr.strip()[-2000:]}"
        )
    return json.loads(result.stdout)


def trivy_db_updated_at(trivy: str) -> datetime | None:
    result = subprocess.run(
        [trivy, "version", "--format", "json"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    if result.returncode != 0:
        return None
    try:
        stamp = json.loads(result.stdout)["VulnerabilityDB"]["UpdatedAt"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None
    try:
        # Trivy prints nanoseconds; keep to microseconds for fromisoformat.
        stamp = re.sub(r"(\.\d{6})\d+", r"\1", str(stamp)).replace("Z", "+00:00")
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def fixable(findings: list[dict[str, str]]) -> dict[str, int]:
    out = {"CRITICAL": 0, "HIGH": 0}
    for f in findings:
        if f["severity"] in out and f["fixed"] and not f["accepted_risk"]:
            out[f["severity"]] += 1
    return out


def scan_digests(
    trivy: str, refs: dict[str, str], report_dir: Path, platform: str, skip_db_update: bool
) -> dict[str, dict]:
    results: dict[str, dict] = {}
    for number, (digest, ref) in enumerate(sorted(refs.items()), start=1):
        report_path = report_dir / f"{number:03d}-image.json"
        command = [trivy, "image", "--scanners", "vuln", "--platform", platform]
        if skip_db_update:
            command.append("--skip-db-update")
        command.extend(("--format", "json", "--output", str(report_path), ref))
        returncode, output = trivy_scan.scan(command)
        if returncode != 0:
            if credential_refused(output):
                print(f"scan of {ref}: the registry refused the credential", file=sys.stderr)
                results[digest] = {"status": "credential error"}
            elif trivy_scan.image_is_unpullable(output):
                results[digest] = {"status": "not pullable"}
            else:
                print(f"scan of {ref} failed (exit {returncode}):\n{output.rstrip()}", file=sys.stderr)
                results[digest] = {"status": "error", "exit": returncode}
            continue
        try:
            counts, findings = trivy_scan.read_report(report_path, ref)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            print(f"could not read Trivy report {report_path}: {error}", file=sys.stderr)
            results[digest] = {"status": "report error"}
            continue
        results[digest] = {
            "status": "scanned",
            "report": report_path.name,
            "counts": counts,
            "fixable": fixable(findings),
            "findings": findings,
        }
    return results


def build_report(
    survey: dict, goatnets: list[dict], results: dict[str, dict], db_at: datetime | None, stale_hours: int, now: datetime
) -> dict:
    age_h = None if db_at is None else round((now - db_at).total_seconds() / 3600, 1)
    out_goatnets = []
    for g in goatnets:
        if g["error"]:
            out_goatnets.append({"goatnet": g["goatnet"], "status": "not scanned", "error": g["error"], "images": []})
            continue
        images = []
        for digest, image in sorted(g["images"].items(), key=lambda kv: kv[1]["ref"]):
            r = results.get(digest, {"status": "error"})
            images.append(
                {
                    "digest": digest,
                    "ref": image["ref"],
                    "components": sorted(image["components"]),
                    "host_count": len(image["hosts"]),
                    "sources": sorted(image["sources"]),
                    "status": r["status"],
                    "counts": r.get("counts"),
                    "fixable": r.get("fixable"),
                }
            )
        out_goatnets.append({"goatnet": g["goatnet"], "status": "scanned", "error": None, "images": images})
    return {
        "schema": SCHEMA,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "survey_generated_at": survey.get("generated_at"),
        "trivy_db": {
            "updated_at": None if db_at is None else db_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "age_hours": age_h,
            "stale": age_h is None or age_h > stale_hours,
            "stale_after_hours": stale_hours,
        },
        "no_digest_pulled": bool(results) and all(r["status"] in NOT_PULLED for r in results.values()),
        "goatnets": out_goatnets,
        "digests": {
            d: {k: v for k, v in r.items() if k in ("status", "report", "findings")} for d, r in sorted(results.items())
        },
    }


def summary_line(report: dict) -> str:
    gs = report["goatnets"]
    scanned = sum(1 for g in gs if g["status"] == "scanned")
    statuses = [d["status"] for d in report["digests"].values()]
    crit = high = fcrit = fhigh = 0
    for d in report["digests"].values():
        for f in d.get("findings") or []:
            if f["accepted_risk"]:
                continue
            if f["severity"] == "CRITICAL":
                crit += 1
                fcrit += bool(f["fixed"])
            elif f["severity"] == "HIGH":
                high += 1
                fhigh += bool(f["fixed"])
    db = report["trivy_db"]
    db_text = "db age unknown, stale" if db["age_hours"] is None else f"db {db['age_hours']}h" + (" stale" if db["stale"] else "")
    return (
        f"deployed-digest-scan: {scanned} goatnet(s) scanned, {len(gs) - scanned} not scanned; "
        f"{len(statuses)} digest(s): {statuses.count('scanned')} scanned, "
        f"{statuses.count('not pullable')} not pullable, "
        f"{statuses.count('credential error')} credential error, "
        f"{len(statuses) - statuses.count('scanned') - sum(statuses.count(s) for s in NOT_PULLED)} error; "
        f"critical {crit} ({fcrit} fixable), high {high} ({fhigh} fixable); {db_text}"
        + ("; NO DIGEST PULLED: check the registry credential" if report["no_digest_pulled"] else "")
    )


def write_html(path: Path, report: dict) -> None:
    e = html.escape
    parts = [
        "<!DOCTYPE html><html lang=en><meta charset=utf-8><title>Deployed digest scan</title>",
        "<style>body{font:14px system-ui,sans-serif;margin:2em}table{border-collapse:collapse;margin:0 0 2em}"
        "td,th{border:1px solid #bbb;padding:3px 8px;text-align:left}th{background:#eee}"
        ".n{text-align:right}</style>",
        "<h1>Deployed digest scan</h1>",
        f"<p>Generated {e(report['generated_at'])} from a survey taken {e(str(report['survey_generated_at']))}. "
        f"Trivy DB updated {e(str(report['trivy_db']['updated_at']))}"
        f"{' (stale)' if report['trivy_db']['stale'] else ''}. Findings are advisory.</p>",
        f"<p><code>{e(summary_line(report))}</code></p>",
    ]
    for g in report["goatnets"]:
        parts.append(f"<h2>{e(g['goatnet'])}</h2>")
        if g["status"] != "scanned":
            parts.append(f"<p>Not scanned: {e(str(g['error']))}</p>")
            continue
        parts.append(
            "<table><tr><th>Image</th><th>Components</th><th>Hosts</th><th>Seen in</th><th>Status</th>"
            + "".join(f"<th>{s}</th>" for s in SEVERITIES)
            + "<th>Fixable crit/high</th></tr>"
        )
        for i in g["images"]:
            c = i["counts"] or {}
            fx = i["fixable"] or {}
            parts.append(
                f"<tr><td><code>{e(i['ref'][:120])}</code></td><td>{e(', '.join(i['components']))}</td>"
                f"<td class=n>{i['host_count']}</td><td>{e(', '.join(i['sources']))}</td><td>{e(i['status'])}</td>"
                + "".join(f"<td class=n>{c.get(s, '-')}</td>" for s in SEVERITIES)
                + f"<td class=n>{fx.get('CRITICAL', '-')}/{fx.get('HIGH', '-')}</td></tr>"
            )
        parts.append("</table>")
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


def default_out_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "goat" / "deployed-digest-scan"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--survey", type=Path, help="a saved `goatbuilder survey --all -o json`; default: run it")
    parser.add_argument("--goatbuilder", default="goatbuilder", help="goatbuilder binary (default: from PATH)")
    parser.add_argument("--out-root", type=Path, default=default_out_root(), help="each run writes a new directory here")
    parser.add_argument("--platform", default="linux/amd64")
    parser.add_argument("--skip-db-update", action="store_true", help="use Trivy's cached DB (offline goatnets)")
    parser.add_argument("--stale-hours", type=int, default=DEFAULT_STALE_HOURS)
    args = parser.parse_args(argv)

    trivy = shutil.which("trivy")
    if not trivy:
        parser.error("Trivy was not found on PATH; install it using docs/operations/trivy-local-scan.md")
    repo_root = Path(__file__).resolve().parents[2]

    try:
        survey = (
            json.loads(args.survey.read_text(encoding="utf-8"))
            if args.survey
            else run_survey(args.goatbuilder, repo_root)
        )
    except (OSError, RuntimeError, json.JSONDecodeError) as error:
        print(f"deployed-digest-scan: NO GOATNET READ: {error}", file=sys.stderr)
        return 2

    goatnets, refs = collect(survey)
    if not any(not g["error"] for g in goatnets):
        print("deployed-digest-scan: NO GOATNET READ: the survey read no goatnet", file=sys.stderr)
        return 2

    now = datetime.now(timezone.utc)
    args.out_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_dir = args.out_root / now.strftime("%Y%m%dT%H%M%SZ")
    suffix = 2
    while True:
        try:
            run_dir.mkdir(mode=0o700)
            break
        except FileExistsError:
            run_dir = args.out_root / f"{now.strftime('%Y%m%dT%H%M%SZ')}-{suffix}"
            suffix += 1

    results = scan_digests(trivy, refs, run_dir, args.platform, args.skip_db_update)
    report = build_report(survey, goatnets, results, trivy_db_updated_at(trivy), args.stale_hours, now)
    failures = sum(1 for r in results.values() if r["status"] in ("error", "report error", "credential error"))
    if report["no_digest_pulled"] and failures == 0:
        failures = 1
    try:
        (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        write_html(run_dir / "report.html", report)
    except OSError as error:
        print(f"could not write the report in {run_dir}: {error}", file=sys.stderr)
        failures += 1
    line = summary_line(report)
    (run_dir / "summary.txt").write_text(line + "\n", encoding="utf-8")
    print(line)
    print(f"report: {run_dir}", file=sys.stderr)
    if failures:
        if report["no_digest_pulled"]:
            print("no digest could be pulled; check the registry credential.", file=sys.stderr)
        print(f"{failures} scan(s) failed; an error is not a clean scan.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
