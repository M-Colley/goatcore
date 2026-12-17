## Works with

| Other project | Version | Why |
|---|---|---|
| [saltlick](https://github.com/usareur-af/saltlick), the peering directory | `v0.7.0` or later | The release goatcore is tested against, written in `ops/release/saltlick.pin`: the federation end-to-end harness runs its image and `tests/test_fed_directory_real.py` runs the directory step against it. `goatbuilder federate` publishes one directory package per partner, and a hosted package may be `federation-package/v2`. With an older directory, the goatbuilder release notes say what to set |
