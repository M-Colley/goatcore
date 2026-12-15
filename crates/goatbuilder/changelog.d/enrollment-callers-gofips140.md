---
heading: For someone deploying
title: Changed: intent signing and the name-snapshot step build on the Go Cryptographic Module
---

The release's intent signing now runs `env GOFIPS140=v1.0.0-c2097c7c go run ./cmd/intent-sign`,
and the stand-up plan's name-snapshot step runs `name-snapshot-sign` the same way, so both
build the enrollment tools on the Go Cryptographic Module v1.0.0 and their start line reports
the module enabled. A dry run prints the command with the `env GOFIPS140=...` prefix, and the
re-sign hint for a stale intent names it. (#3653)
