# Error reference — goat and goatbuilder

Every error goat and goatbuilder print, and every error of a tool they call that they interpret, has a code and a page of its own in [`errors/`](errors/), named by the code: for example [`errors/GB-064.md`](errors/GB-064.md) or [`errors/E_OFF_MESH.md`](errors/E_OFF_MESH.md). Each page says what the error means, why it happens, what to do and where to read more.

The pages are generated from [`ops/errors/catalog.yaml`](../../ops/errors/catalog.yaml) by `ops/ci/check-error-catalog.py --write`. This index is written by hand and lists no codes, so a pull request that adds a code changes only the catalog and that code's own page.

## Look a code up

- Offline, from either binary: `goat explain <code>` or `goatbuilder explain <code>`.
- Paste any error text to `goat explain -` or `goatbuilder explain -` to have it interpreted.
- The table of every code, printed from the catalog: `python3 ops/ci/check-error-catalog.py --table`.

## Code shapes

| Shape | Printed by |
|---|---|
| `E_*` | goat ([goat-cli-error-codes.md](../design/goat-cli-error-codes.md)) |
| `GB-NNN` | goatbuilder |
| `X-<TOOL>-NNN` | a tool goat and goatbuilder call (ssh, ansible, op, netbird and others), carried and interpreted by both |

How errors are interpreted: [error-interpretation.md](../design/error-interpretation.md) (ADR 1199).
