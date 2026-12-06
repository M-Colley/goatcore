---
heading: For someone deploying
title: Changed: an intent hashes only its own goatnet's pin rows; sign each goatnet's intent once
---

Each goatnet's intent recorded the hash of the whole of
`ops/pins/fleet-pins.yaml` (and of `ops/pins/lite-pins.yaml` for a lite
goatnet), so changing one goatnet's row, such as adding a joining site to its
`members:`, made every goatnet's intent stale and needed every CA holder to
sign again. An intent now records the hash of its own goatnet's part of each
table: its `goatnets:` row, every component definition, and the deviations for
the goatnet or its members. Another goatnet's rows no longer move it; a change
to a component definition still moves every intent.

Once, after taking this release, every committed intent's `sources` changes,
so regenerate and sign each goatnet's intent:

1. Regenerate the pins and intents: `goatbuilder pins` (or
   `python3 ops/pins/generate-pins.py`).
2. For each goatnet, its CA holder signs its intent:
   `go run ./ops/enrollment/cmd/intent-sign --intent ops/consistency/intent/<goatnet>/intent.json --root-key <ca-state-dir>/ca.key.age --age-identity ~/.config/age/keys.txt`
3. Commit the intents and their `.sig` files; `goatbuilder pins --check` passes.

Also new: `goatbuilder validate` and `goatbuilder doctor` refuse an
`ops/goatbuilder/goatbuilder.yaml` that differs from what
`ops/goatbuilder/gen-config.py` generates from its sources (GB-613), one row
per difference. Put the change in its source (a site goes into the goatnet's
`members:` in the pins), then run `python3 ops/goatbuilder/gen-config.py` (#2500).
