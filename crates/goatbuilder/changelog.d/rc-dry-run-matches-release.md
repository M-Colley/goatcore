---
heading: For someone contributing
title: Fixed: rc.sh's dry run on an assembled tree prints the commands goatbuilder release prints
---

On goatcore plus an overlay, `rc.sh --dry-run` and `goatbuilder release --dry-run` now print the same steps, so `ops/goatbuilder/parity-release.sh` passes there; it takes quotes out of `DRY:` lines on both sides (#2893).
