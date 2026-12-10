---
heading: For someone deploying
title: Added: goatbuilder restore-check, the data-only check on a restore in an eviction rebuild
---

`goatbuilder restore-check <path> --kind files` checks a restored directory, or one file, before an eviction rebuild loads it (ADR 1319 decision 9). It refuses executables, scripts and files with an executable mode bit, Python pickles and Java serialized objects, private keys and certificates, SSH keys and `authorized_keys` files, container images and archives it cannot look inside, systemd units, cron entries, links and setuid files, naming each path, with GB-674; gzip files are read through. `--json` prints one canonical `goat-restore-check/v1` object for the import's validation record. `--kind postgres` is designed, not built. Design: `docs/design/phoenix-restore-check.md`. The verb changes nothing.
