# Daily scan of deployed image digests

`ops/scripts/deployed-digest-scan.py` scans, with Trivy, every image digest the goatnets actually run, and
writes a report. It never blocks a deploy, a release or a pull request: findings are information for the
people who maintain the goatnet. This is the daily scan of deployed images that
[ADR 0820](../adr/0820-continuous-vuln-scanning.md) calls for.

Status: **built** (the script, its fixture tests in CI, and the systemd units). Installing the units on a
machine is an operator's act; this repository ships them and installs nothing.

## What it scans

The deployed set comes from `goatbuilder survey --all -o json`, which reads every goatnet's hosts and changes
nothing on them. For each goatnet the script takes:

- the digest in each host's newest deploy-ledger row per component (goatbuilder's record of what it deployed);
- the registry digests of every container on each host, running or stopped.

The union of the two is that goatnet's scan set. A host that runs something other than the declared pin is
scanned at the digest it actually runs. A ref with no `sha256:` digest, such as a release tag, is not an image
and is left out. Each digest is scanned once, however many goatnets run it.

The weekly Trivy workflow (`.github/workflows/trivy-advisory.yml`) scans the digests `ops/pins/fleet-pins.yaml`
declares. This scan reads what the hosts report, so the two answer different questions: what is declared, and
what is running.

## Run it

```bash
ops/scripts/deployed-digest-scan.py                       # runs goatbuilder survey itself
ops/scripts/deployed-digest-scan.py --survey survey.json  # scans a saved survey
ops/scripts/deployed-digest-scan.py --skip-db-update      # use Trivy's cached database (no internet)
```

Run it from a goatcore checkout on a machine where `goatbuilder survey --all` reaches the goatnets, with
`trivy` on `PATH` ([trivy-local-scan.md](trivy-local-scan.md)) and a registry credential that can pull the
images. Each run writes a new directory under `--out-root` (default `$XDG_STATE_HOME/goat/deployed-digest-scan/`,
or `~/.local/state/goat/deployed-digest-scan/`), mode 0700:

| File | Holds |
|---|---|
| `report.json` | per goatnet: each digest, the components and number of hosts that run it, whether the ledger, the containers or both named it, its status and its counts by severity; per digest: the findings |
| `report.html` | the same, as tables |
| `summary.txt` | the one line the run also prints |
| `NNN-image.json` | Trivy's own report for each digest |

The report names goatnets and components, so it stays in the operator's private record. The summary line
carries counts only:

```text
deployed-digest-scan: 2 goatnet(s) scanned, 1 not scanned; 5 digest(s): 4 scanned, 1 not pullable, 0 credential error, 0 error; critical 3 (2 fixable), high 7 (1 fixable); db 6.5h
```

"Fixable" counts findings that have a fixed version and are not on the accepted-risk list in
`ops/scripts/trivy-scan.py`.

## Read the result

| Exit | Means |
|---|---|
| 0 | every digest was scanned or is not pullable. Findings, if any, are in the report |
| 1 | at least one scan failed, the registry refused the credential for a digest, no digest could be pulled at all, or a report could not be read or written. An error is not a clean scan |
| 2 | no goatnet could be read (the survey failed, or every goatnet's read failed). Nothing was scanned |

A goatnet whose read failed is listed as **not scanned** with the survey's reason, never as clean. A digest
the registry does not serve (denied, unknown manifest) is **not pullable**: a warning, as in the weekly scan.
A digest the registry answers with `unauthorized` is a **credential error**: the machine's registry credential
was refused. When no digest at all could be pulled, the summary line ends `NO DIGEST PULLED: check the registry
credential` and the run exits 1, since an expired credential can make every digest look unpublished.
The vulnerability database's age is in the report; past 48 hours (`--stale-hours`) the run marks it
**stale**, since an old database misses recent advisories.

## Install the daily timer

The units are user units in `ops/scripts/systemd/`. They read their settings from
`~/.config/goat/deployed-digest-scan.env`:

```bash
mkdir -p ~/.config/goat ~/.config/systemd/user
printf 'GOAT_CHECKOUT=%s\nGOAT_SCAN_ARGS=\n' "$PWD" > ~/.config/goat/deployed-digest-scan.env
cp ops/scripts/systemd/goat-deployed-scan.service ops/scripts/systemd/goat-deployed-scan.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now goat-deployed-scan.timer
```

The timer runs once a day at a random time within the first hour, and a day missed while the machine was off
runs at the next boot (`Persistent=true`). `journalctl --user -u goat-deployed-scan` shows each run's summary
line. On a machine with no internet access, set `GOAT_SCAN_ARGS=--skip-db-update` and keep Trivy's database
current by other means.

## Designed, not built

- Routing high and critical findings to Alertmanager, and grype as a second scanner (ADR 0820).
- Pulling images and the Trivy database from the goatnet's own registry, for goatnets with no internet access.
- A short-lived registry read credential for the pulls, in place of the machine's existing docker credential.
