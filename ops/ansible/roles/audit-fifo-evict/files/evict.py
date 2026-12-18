#!/usr/bin/env python3
"""Version-aware, bounded FIFO eviction for the GOVERNANCE audit middle tier."""
import argparse
import datetime as dt
import fcntl
import heapq
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time
import uuid


class Failure(RuntimeError):
    code = 3


class QuotaRefused(Failure):
    """The store refused a write because the bucket is at its hard quota."""


# The error code the object store answers a write with when the bucket is at its
# hard quota (measured on the pinned MinIO server with the pinned mc client).
QUOTA_CODES = frozenset({"XMinioAdminBucketQuotaExceeded"})
# After a delete at the quota, the same store accepted writes again about 10 s
# later. A pass that has freed an hour at the quota retries its record that
# long before it keeps the record on this host for the next run.
QUOTA_RETRIES, QUOTA_RETRY_SECONDS = 3, 10


def error_codes(output):
    """The S3 error codes in mc's JSON error rows, ignoring anything unparseable."""
    codes = set()
    for line in output.splitlines():
        try:
            row = json.loads(line)
            code = row["error"]["cause"]["error"]["Code"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(code, str):
            codes.add(code)
    return codes


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure("invalid command line: " + message)


def atomic_json(path, value):
    fd, name = tempfile.mkstemp(prefix=".evict-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


# The fields of a listing row the engine reads; a listing keeps only these, so
# its memory is bounded by ROW_LIMIT rather than by mc's output size.
ROW_FIELDS = ("status", "type", "key", "size", "versionId", "lastModified", "error")


class MC:
    OUTPUT_LIMIT = 128 * 2**20
    # A listing longer than this is refused rather than acted on in part.
    ROW_LIMIT = 500_000
    TIMEOUT = 180
    def __init__(self, config):
        self.config = config

    def command(self, *args, stdin=None, listing=False):
        argv = ["docker", "run", "--rm", "--network", "host", "--env-file",
                self.config["env_file"]]
        if stdin is not None:
            argv += ["--interactive"]
        ca_path = self.config.get("ca_path") or ""
        config_dir = []
        if ca_path:
            # HTTPS storage (GHSA-9qmp): mc verifies the server against the site CA
            # alone. Never --insecure. mc reads <config-dir>/certs/CAs, and Go also
            # reads SSL_CERT_FILE and SSL_CERT_DIR, falling back to the system roots
            # when they are unset or empty, so SSL_CERT_FILE names the site CA and
            # SSL_CERT_DIR an empty directory. mc writes its own config into
            # --config-dir, and the image runs as a non-root user, so both
            # directories are private in-memory ones, fresh per run.
            argv += ["-e", "MC_CONFIG_DIR=/mc-config",
                     "-e", "SSL_CERT_FILE=/mc-config/certs/CAs/storage-ca.crt",
                     "-e", "SSL_CERT_DIR=/mc-no-system-certs",
                     "--tmpfs", "/mc-config:rw,mode=1777",
                     "--tmpfs", "/mc-no-system-certs:mode=0555",
                     "-v", ca_path + ":/mc-config/certs/CAs/storage-ca.crt:ro"]
            config_dir = ["--config-dir", "/mc-config"]
        argv += ["--entrypoint", "mc", self.config["mc_image"], *config_dir, "--json", *args]
        process = None
        output = bytearray()
        rows = []
        selector = selectors.DefaultSelector()
        try:
            process = subprocess.Popen(argv, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + self.TIMEOUT
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Failure("mc command timed out")
                events = selector.select(remaining)
                for key, _ in events:
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    output.extend(chunk)
                    if listing:
                        # Parse whole lines as they arrive and keep the fields
                        # the engine reads, so a long listing is bounded in rows.
                        end = output.rfind(b"\n")
                        if end >= 0:
                            rows.extend(compact(line) for line in output[:end].splitlines() if line.strip())
                            del output[:end + 1]
                            if len(rows) > self.ROW_LIMIT:
                                raise Failure("mc listing exceeds the row limit; refusing a partial plan")
                    if len(output) > self.OUTPUT_LIMIT:
                        raise Failure("mc listing exceeds the bounded output budget; refusing a partial plan")
            process.wait(timeout=max(0.1, deadline - time.monotonic()))
        except (OSError, subprocess.SubprocessError):
            raise Failure("mc command could not complete") from None
        finally:
            selector.close()
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                process.stdout.close()
        if listing and output.strip():
            rows.extend(compact(line) for line in output.splitlines() if line.strip())
        if process.returncode:
            if error_codes(output) & QUOTA_CODES:
                raise QuotaRefused("mc " + args[0] + " refused: the bucket is at its quota")
            raise Failure("mc " + args[0] + " failed; credentials and provider output withheld")
        if not listing:
            try:
                rows = [json.loads(line) for line in output.splitlines() if line.strip()]
            except ValueError:
                raise Failure("mc returned malformed JSON") from None
        if any(not isinstance(row, dict) or row.get("status") != "success" for row in rows):
            raise Failure("mc returned an unsuccessful result")
        return rows

    def used(self, target):
        rows = self.command("du", "--versions", target)
        if len(rows) != 1 or type(rows[0].get("size")) is not int or rows[0]["size"] < 0:
            raise Failure("bucket size is missing or invalid")
        return rows[0]["size"]

    def versions(self, target, prefix=""):
        """Every version under prefix, keys given from the bucket root."""
        rows = self.command("ls", "--recursive", "--versions", target + "/" + prefix, listing=True)
        for row in rows:
            if isinstance(row.get("key"), str):
                row["key"] = prefix + row["key"]
        return rows

    def children(self, target, prefix=""):
        """One level under prefix: folders and objects, keys relative to it."""
        return self.command("ls", "--versions", target + "/" + prefix, listing=True)

    def remove(self, target, version):
        if not self.command("rm", "--bypass", "--version-id", version, target):
            raise Failure("version removal returned no confirmation")

    def trail(self, source, target):
        # The journal stays 0600 root: the evictor opens it and streams it to
        # mc on standard input, so the non-root client image never reads a
        # host file.
        with open(source, "rb") as stream:
            if not self.command("pipe", "--quiet", target, stdin=stream):
                raise Failure("eviction trail upload returned no confirmation")


def compact(line):
    try:
        row = json.loads(line)
    except ValueError:
        raise Failure("mc returned malformed JSON") from None
    if not isinstance(row, dict):
        raise Failure("mc returned an unsuccessful result")
    return {field: row[field] for field in ROW_FIELDS if field in row}


LAYOUTS = ("audit-hour", "object-date")


def validate(config):
    for key in ("quota_gib", "high_pct", "low_pct", "batch_hours", "max_pass_pct"):
        if type(config.get(key)) is not int:
            raise Failure(key + " must be an integer")
    if not (config["quota_gib"] > 0 and 0 < config["low_pct"] < config["high_pct"] <= 100
            and config["batch_hours"] > 0 and 0 < config["max_pass_pct"] < 100):
        raise Failure("invalid quota, water marks or pass bounds")
    for key in ("bucket", "alias"):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", config[key]):
            raise Failure("invalid " + key)
    if not re.fullmatch(r"[a-zA-Z0-9._-]+(?:/[a-zA-Z0-9._-]+)*", config["trail_prefix"]):
        raise Failure("invalid trail prefix")
    if any(part in (".", "..") for part in config["trail_prefix"].split("/")):
        raise Failure("unsafe trail prefix")
    if config.get("layout", "audit-hour") not in LAYOUTS:
        raise Failure("layout must be one of " + ", ".join(LAYOUTS))
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", config.get("trail_bucket") or config["bucket"]):
        raise Failure("invalid trail_bucket")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*\.prom", config.get("metrics_file", "audit_fifo_evict.prom")):
        raise Failure("invalid metrics_file")
    ca_path = config.get("ca_path") or ""
    if ca_path and (not ca_path.startswith("/") or ".." in ca_path.split("/") or ":" in ca_path):
        raise Failure("ca_path must be an absolute path")


def modified_hour(row):
    # mc runs in the client container in UTC and prints times with "Z"; the
    # cut to 19 characters drops fractions and any offset, so a listing in
    # another zone would group by local hour.
    value = row.get("lastModified")
    if not isinstance(value, str):
        raise Failure("version listing lacks a modification time")
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00")[:19])
    except ValueError:
        raise Failure("invalid modification time in listing") from None
    return stamp.replace(minute=0, second=0, microsecond=0)


def oldest_groups(rows, trail_prefix, layout="audit-hour", listed=""):
    """Group versions by hour, oldest first. audit-hour reads the hour from the
    key (SITE/YYYY/MM/DD/HH/...); object-date from the version's own time.
    listed is the prefix that was listed, the group label for audit-hour."""
    groups = {}
    seen = set()
    for row in rows:
        key, size, version = row.get("key"), row.get("size"), row.get("versionId")
        if not isinstance(key, str):
            raise Failure("listing has no object key")
        if trail_prefix is not None and (key == trail_prefix or key.startswith(trail_prefix + "/")):
            continue
        if any(part in (".", "..") for part in key.split("/")):
            raise Failure("unexpected object key; refusing to guess deletion scope")
        if layout == "audit-hour":
            match = re.fullmatch(r"([a-zA-Z0-9._-]+)/(\d{4})/(\d{2})/(\d{2})/(\d{2})/(.+)", key)
            if not match:
                raise Failure("unexpected audit object shape; refusing to guess deletion scope")
            try:
                stamp = dt.datetime(*map(int, match.groups()[1:5]))
            except ValueError:
                raise Failure("invalid date in audit object key") from None
            prefix = "/".join(key.split("/")[:5])
        else:
            stamp = modified_hour(row)
            prefix = stamp.strftime("%Y/%m/%d/%H")
        if type(size) is not int or size < 0 or not isinstance(version, str) or not version:
            raise Failure("version listing lacks a valid size or version ID")
        if (key, version) in seen:
            raise Failure("duplicate object version in listing")
        seen.add((key, version))
        group = groups.setdefault(prefix, {"prefix": prefix, "stamp": stamp, "listed": listed,
                                          "size": 0, "versions": []})
        group["size"] += size
        group["versions"].append({"key": key, "version": version, "size": size,
                                  "modified": row.get("lastModified") or ""})
    return sorted(groups.values(), key=lambda group: (group["stamp"], group["prefix"]))


def folders(backend, target, prefix, pattern):
    """The folder names one level under prefix, oldest first. Anything else at
    that level is an unexpected shape."""
    names = []
    for row in backend.children(target, prefix):
        key = row.get("key")
        if row.get("status") != "success" or row.get("type") != "folder" or not isinstance(key, str) \
                or not re.fullmatch(pattern + "/", key):
            raise Failure("unexpected audit object shape; refusing to guess deletion scope")
        names.append(key[:-1])
    return sorted(names)


def audit_hours(backend, target, trail_prefix):
    """Each SITE/YYYY/MM/DD/HH prefix, oldest first across sites, found by listing
    one level at a time and only as far as the pass reads: the bucket is never
    listed whole."""
    trail_top = trail_prefix.split("/")[0] if trail_prefix else None

    def walk(site):
        for year in folders(backend, target, site + "/", r"\d{4}"):
            for month in folders(backend, target, f"{site}/{year}/", r"\d{2}"):
                for day in folders(backend, target, f"{site}/{year}/{month}/", r"\d{2}"):
                    for hour in folders(backend, target, f"{site}/{year}/{month}/{day}/", r"\d{2}"):
                        yield f"{year}{month}{day}{hour}", f"{site}/{year}/{month}/{day}/{hour}"

    # The trail's own top folder is never data. Its objects are left alone.
    sites = [site for site in folders(backend, target, "", r"[a-zA-Z0-9._-]+") if site != trail_top]
    return heapq.merge(*(walk(site) for site in sites))


def groups_oldest_first(config, backend, target):
    """Hour groups, oldest first, read lazily so a pass lists only what it uses."""
    own_trail = config["trail_prefix"] if trail_target(config) == target else None
    if config.get("layout", "audit-hour") == "object-date":
        yield from oldest_groups(backend.versions(target), own_trail, "object-date")
        return
    for _, prefix in audit_hours(backend, target, own_trail):
        listed = prefix + "/"
        found = oldest_groups(backend.versions(target, listed), own_trail, "audit-hour", listed)
        if len(found) > 1 or (found and found[0]["prefix"] != prefix):
            raise Failure("unexpected audit object shape; refusing to guess deletion scope")
        yield from found


def part_of(group, room):
    """The oldest versions of an hour that fit in room bytes."""
    taken, size = [], 0
    for item in sorted(group["versions"], key=lambda v: (v["modified"], v["key"], v["version"])):
        if size + item["size"] > room:
            break
        taken.append(item)
        size += item["size"]
    return {**group, "size": size, "versions": taken}


def trail_target(config):
    return config["alias"] + "/" + (config.get("trail_bucket") or config["bucket"])


def metrics(config, used, prefixes, freed, result, total, over_high=0):
    directory = Path(config["textfile_dir"])
    if not directory.is_dir():
        raise Failure("node exporter textfile directory is missing")
    values = {
        "bucket_used_bytes": ("gauge", used), "quota_bytes": ("gauge", config["quota_gib"] * 2**30),
        "over_high_water": ("gauge", over_high),
        "objects_total": ("gauge", prefixes), "bytes_total": ("gauge", freed),
        "hour_prefixes_total": ("counter", total),
        "last_run_timestamp_seconds": ("gauge", int(time.time())),
        "last_result": ("gauge", result),
    }
    lines = []
    for suffix, (kind, value) in values.items():
        name = "goat_audit_evict_" + suffix
        lines += ["# HELP " + name + " audit middle-tier eviction measurement",
                  "# TYPE " + name + " " + kind,
                  name + '{bucket="' + config["bucket"] + '"} ' + str(value)]
    fd, name = tempfile.mkstemp(prefix=".audit-fifo-", dir=directory)
    # node_exporter reads the textfile directory as an unprivileged user, so the
    # (non-secret) metrics file is world-readable; mkstemp creates it 0600.
    os.fchmod(fd, 0o644)
    with os.fdopen(fd, "w") as stream:
        stream.write("\n".join(lines) + "\n")
    os.replace(name, directory / config.get("metrics_file", "audit_fifo_evict.prom"))


def report_held(pending):
    """The eviction record is on this host only. Say so on every run, until it
    uploads; the run publishes last_result 3, which AuditEvictorOperationFailed
    alerts on."""
    if pending.exists():
        print("audit-fifo-evict: ERROR the eviction record is held on this host, "
              "not yet in the bucket; it is retried first on every run: " + str(pending))


def upload_record(backend, source, target, freed_at_quota):
    """Upload the eviction record; retry a quota refusal only after this pass
    has deleted at the quota, when room is on its way."""
    left = QUOTA_RETRIES if freed_at_quota else 0
    while True:
        try:
            return backend.trail(source, target)
        except QuotaRefused:
            if not left:
                raise
            left -= 1
            time.sleep(QUOTA_RETRY_SECONDS)


# Written when a measurement finds the bucket empty: with nothing stored there
# is nothing a pass could delete that a person would have to accept first, so
# eviction runs on this bucket from then on without a configuration step.
EMPTY_MARKER = "evict-from-empty.json"


def run(config, backend, evict=False, mark_empty=False):
    validate(config)
    directory = Path(config["state_dir"])
    state_path, pending = directory / "state.json", directory / "pending-pass.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {
        "bucket": config["bucket"], "prefixes_total": 0}
    if state.get("bucket") != config["bucket"]:
        raise Failure("persisted eviction count belongs to a different bucket")
    total = state["prefixes_total"]
    if type(total) is not int or total < 0:
        raise Failure("invalid persisted eviction count")
    target = config["alias"] + "/" + config["bucket"]
    quota = config["quota_gib"] * 2**30
    used, prefixes, freed, result = 0, 0, 0, 1
    journal = None
    over = lambda: 1 if used >= quota * config["high_pct"] // 100 else 0
    try:
        result = 3
        # The record of an earlier pass that is still on this host goes to the
        # bucket first, on every run, measure-only ones included, before even
        # the usage read, so a failed measurement never keeps it here. A journal
        # surviving a crash records both confirmed and pending actions.
        # quota_full: the store refuses every write, the trail included, until
        # something is deleted. Refusing to delete then would leave the bucket
        # full for good, so the pass frees the oldest hour only, with its record
        # kept on this host, and uploads the record once there is room. That
        # holds only when the record goes to the bucket being evicted: deleting
        # from another bucket frees nothing where the record goes, so there a
        # quota refusal is a failure like any other. Any other upload failure
        # raises here, before anything is deleted.
        own_trail = trail_target(config) == target
        quota_full, held = False, None
        if pending.exists():
            previous = json.loads(pending.read_text())
            if not previous["trail_key"].startswith(config["trail_prefix"] + "/"):
                raise Failure("pending trail target is outside the configured trail")
            try:
                backend.trail(pending, trail_target(config) + "/" + previous["trail_key"])
                pending.unlink()
            except QuotaRefused:
                if not own_trail:
                    raise
                held = previous
        # With nothing held, a failed usage read is a measurement failure (1);
        # with a record still held, it is an operation failure (3).
        result = 3 if held is not None else 1
        used = backend.used(target)
        result = 3
        if not evict:
            if held is not None:
                # A held record is an operation failure, whatever the mode.
                return 3
            marker = directory / EMPTY_MARKER
            if mark_empty and used == 0 and not marker.exists():
                atomic_json(marker, {"bucket": config["bucket"], "used_bytes": 0,
                                     "measured_at": dt.datetime.now(dt.timezone.utc).isoformat()})
                print("audit-fifo-evict: " + config["bucket"] + " is empty; eviction is on for it "
                      "from now on (" + str(marker) + ")")
            # The finally block publishes `result`, so it carries this pass's
            # outcome: 4 over high-water, 0 below it.
            result = 4 if over() else 0
            if result == 4:
                # Observation of a breached threshold is not a success: the
                # bucket is at or past high-water, eviction is disabled, and
                # uploads will be refused at the quota. Exit non-zero so the
                # timer unit fails loudly instead of printing result=0.
                print("audit-fifo-evict: WARNING used is at or over the "
                      "high-water mark and eviction is DISABLED (measure-only)")
                return 4
            return 0
        if held is not None:
            # This pass continues the held record under the same key.
            journal, quota_full = held, True
            journal["quota_refused_passes"] = journal.get("quota_refused_passes", 0) + 1
        if used < quota * config["high_pct"] // 100:
            result = 0
            return 0
        budget = used * config["max_pass_pct"] // 100
        limit = max(quota * config["low_pct"] // 100, used - budget)
        groups = groups_oldest_first(config, backend, target)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y/%m/%d")
        if journal is None:
            journal = {"event": "AuditMiddleTierEviction", "bucket": config["bucket"],
                       "trail_key": config["trail_prefix"] + "/" + stamp + "/" + str(uuid.uuid4()) + ".json",
                       "used_before_bytes": used, "byte_budget": budget, "attempts": []}
        charged = 0
        # Each condition is checked before the next hour is listed, so a pass
        # lists no hour it will not act on.
        while not (used <= limit or prefixes >= config["batch_hours"] or (quota_full and prefixes)):
            group = next(groups, None)
            if group is None:
                break
            partial = group["size"] > budget - charged
            if partial:
                # Never leap over an oversized hour to delete newer data. The
                # oldest hour of a pass larger than the budget is deleted in
                # part, its oldest versions first; a single version larger
                # than the whole budget stops the pass.
                if prefixes:
                    break
                group = part_of(group, budget - charged)
                if not group["versions"]:
                    break
            before = used
            group_attempts = [{**version, "confirmed": False} for version in group["versions"]]
            journal["attempts"].extend(group_attempts)
            atomic_json(pending, journal)
            if not quota_full:
                # The plan for this hour is in the bucket before any of its
                # versions is deleted, so a pass that cannot write its trail
                # deletes nothing. Any other upload failure ends the pass here.
                try:
                    backend.trail(pending, trail_target(config) + "/" + journal["trail_key"])
                except QuotaRefused:
                    if not own_trail:
                        raise
                    quota_full = True
                    journal["quota_refused_passes"] = journal.get("quota_refused_passes", 0) + 1
                    if prefixes:
                        # This pass has already made room; the record lands first.
                        del journal["attempts"][-len(group_attempts):]
                        atomic_json(pending, journal)
                        break
                    atomic_json(pending, journal)
            try:
                for attempt in group_attempts:
                    backend.remove(target + "/" + attempt["key"], attempt["version"])
                    charged += attempt["size"]
                    attempt["confirmed"] = True
            finally:
                atomic_json(pending, journal)
            prefixes += 1
            total += 1
            atomic_json(state_path, {"bucket": config["bucket"], "prefixes_total": total})
            used = backend.used(target)
            freed += max(0, before - used)
            if group["size"] and used >= before:
                remaining = {(row.get("key"), row.get("versionId"))
                             for row in backend.versions(target, group["listed"])}
                if any((v["key"], v["version"]) in remaining for v in group["versions"]):
                    raise Failure("version removals produced no measured quota relief")
            if partial:
                break
        result = 0 if used <= quota * config["low_pct"] // 100 else 2
    except Failure as error:
        if result == 1:
            error.code = 1
        raise
    finally:
        # Persist failures too. A failed trail remains on disk and must upload
        # before another destructive pass; it never becomes an accepted rc=2.
        try:
            if journal is not None and journal["attempts"]:
                journal.update(data_used_after_bytes=used, result_before_trail=result)
                atomic_json(pending, journal)
                upload_record(backend, pending, trail_target(config) + "/" + journal["trail_key"],
                              quota_full and prefixes > 0)
                pending.unlink()
                used = backend.used(target)
                freed = max(0, journal["used_before_bytes"] - used)
                if result in (0, 2):
                    result = 0 if used <= config["quota_gib"] * 2**30 * config["low_pct"] // 100 else 2
        except Failure:
            result = 3
            report_held(pending)
            metrics(config, used, prefixes, freed, result, total, over_high=over())
            raise
        if pending.exists():
            result = 3
            report_held(pending)
        try:
            metrics(config, used, prefixes, freed, result, total, over_high=over())
        except (OSError, Failure):
            # If publication recovers, expose the failed operation rather than
            # the measurement outcome. A persistent failure leaves the prior
            # timestamp intact so the stale-metrics alert can detect it.
            metrics(config, used, prefixes, freed, 3, total, over_high=over())
            raise
    return result


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--measure-only", action="store_true")
    mode.add_argument("--evict", action="store_true")
    parser.add_argument("--mark-empty", action="store_true",
                        help="with --measure-only: record that an empty bucket may be evicted")
    try:
        args = parser.parse_args()
        config = json.loads(args.config.read_text())
        with (Path(config["state_dir"]) / ".evict.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.mark_empty and args.evict:
                raise Failure("--mark-empty goes with a measurement, not --evict")
            result = run(config, MC(config), evict=args.evict, mark_empty=args.mark_empty)
        print("audit-fifo-evict: result=" + str(result))
        return result
    except Failure as error:
        print("audit-fifo-evict: FAILED " + str(error))
        return error.code
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("audit-fifo-evict: FAILED " + str(error))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
