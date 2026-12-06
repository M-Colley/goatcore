# One file per error code

Every error code added from now on is one file here, named for the code and holding that one entry as a YAML mapping, for example `GB-470.yaml`:

```yaml
code: GB-470
tool: goatbuilder
title: the claim, in the words an operator uses
what: what happened, one or two sentences
causes:
  - the likely reason
fixes:
  - what to do
read: docs/design/goatbuilder.md
exit: 2
matches:
  - "GB-470: "
```

The fields are the ones described at the top of [`../catalog.yaml`](../catalog.yaml), which holds the schema and every entry written before this directory existed. The two together are one catalog (ADR 1199, as amended by ADR 1281): both binaries embed both, and `ops/ci/check-error-catalog.py` checks codes are unique across both. Because each new code is its own file, two pull requests that each add a code do not conflict.

After adding a file, run `python3 ops/ci/check-error-catalog.py --write` to generate the code's page.
