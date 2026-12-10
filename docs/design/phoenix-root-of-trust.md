# Phoenix root of trust: `goatbuilder rebuild-check`

| Field | Value |
|---|---|
| Status | **Built in part.** `goatbuilder rebuild-check` (`crates/goatbuilder/src/rebuild_check.rs`) is built: its six rows, the release row's check, the approvers row's key types and token statements, the offline-CA and workstation rows from signed records (§5), the refusal (GB-673) and the `goat-root-of-trust/v1` record. Each built part is unit-tested on synthetic material and not measured on a real release: no release carries an offline bundle yet ([ADR 1317](../adr/1317-each-release-carries-one-offline-verification-bundle-checked-from-the-trust-goatbuilder-holds.md)). **Designed, not built:** the images and configuration-commit rows, the history half of the approvers row, and the calls from `extract` and `import` in eviction mode. It builds decision 8 of ADR 1319 |
| Companions | [`phoenix-site-extract.md`](phoenix-site-extract.md) (the extract and `goatnet_rebuild_approvers`); [`phoenix-import.md`](phoenix-import.md) (the import, its validation record) |
| Audience | Whoever builds the remaining rows or wires the check into `extract` and `import`, and the approvers who read its result on the review page |

## 1. What the check is

An eviction rebuild is only as trustworthy as the software, configuration and keys it is rebuilt from,
and the computer it is run from. ADR 1319 decision 8 names six points to verify before the first site is
burnt down. `goatbuilder rebuild-check` checks them in that order and passes only when all six pass. A
hygiene rebuild needs no root-of-trust check: decision 8 applies to an eviction rebuild only.

```
goatbuilder rebuild-check <ENV> --mode eviction --compromised-since <TIME> --scope <SITE,...> --release-dir <DIR> --version <VERSION> --bundle <BUNDLE> \
    [--workstation <FILE>] [--ca-custody <FILE>] [--token-statement <FILE>]... [--json]
goatbuilder rebuild-check <ENV> --mode hygiene
```

`<ENV>` must be declared in `ops/goatbuilder/goatbuilder.yaml` (GB-241). In eviction mode
`--compromised-since` (RFC 3339, the earliest time the intruder may have been in), `--scope` (the sites
presumed compromised, comma-separated, as `extract --mode eviction` takes them), `--release-dir`,
`--version` and `--bundle` are required; leaving one out, a time that is not RFC 3339, or a `--version`
that is not a version, is a usage error (GB-242). The record flags are optional on the command line, but
the row each one feeds fails without it. The verb reads the checkout and the files it is given, and changes
nothing.

## 2. The six rows

Each row has an outcome, `PASS`, `FAIL` or `NOT BUILT`, and a one-line reason. `NOT BUILT` means the
row's check does not exist yet, so the row cannot pass.

| # | Row (`what`) | Check | Status |
|---|---|---|---|
| 1 | `release` | `update verify-release --bundle` on the release the rebuild runs (`update/offline.rs`, ADR 1317): both `SHA256SUMS` signatures against the declared release signers ([ADR 1252](../adr/1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md)), every file's digest, each binary's signature, provenance and SBOM, and the source commit. `PASS` only when the verifier passes; otherwise `FAIL` with the verifier's code and reason (GB-261, GB-074, GB-647, GB-648 or GB-649). No `--signer` is taken: only the declared signers count | built |
| 2 | `images` | each image's provenance and SBOM checked before use ([ADR 1318](../adr/1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md)) | designed, not built; always `NOT BUILT` |
| 3 | `configuration commits` | every overlay commit since the last reviewed baseline checked with `git verify-commit` against the overlay's allowed signers | designed, not built; always `NOT BUILT` |
| 4 | `extract signer and approvers` | every key on `goatnet_rebuild_approvers` is a FIDO2 hardware key (`sk-ssh-ed25519@openssh.com` or `sk-ecdsa-sha2-nistp256@openssh.com`); the list is read at a signed commit older than `compromised_since`; a change after that time carries a second approver's signature; each approver records that their token was not used on a host in scope (a signed token statement, §5) | key types and token statements built; the list's history designed, not built |
| 5 | `offline CA` | a custody record (§5), signed by its custodian, showing the goatnet's offline CA was never on a host in scope, or that it was rotated after `compromised_since` | built |
| 6 | `administrative workstation` | the operator's signed record (§5) that the workstation was installed from known-good media for this rebuild, never joined the goatnet's mesh, and runs the goatbuilder verified in row 1: the record's `goatbuilder_sha256` must equal the SHA-256 of the goatbuilder running the check, and that digest must be one listed in the `SHA256SUMS` row 1 verified (so row 6 fails whenever row 1 does) | built |

**Row 4 in detail.** The list is read as `goatbuilder extract` reads it (`extract::approvers`): for each
declared site of the environment, `goatnet_rebuild_approvers` in `group_vars/<site>_hosts/`, else
`group_vars/all/`; with no sites declared, the environment's groups. A key that is not a FIDO2 type
makes the row `FAIL` and names each such approver and key type. No list, or a malformed entry, makes the
row `FAIL` with GB-652's message; the other rows are still reported. An empty list makes the row `FAIL`. Then every
approver must have a token statement (§5) that holds; a statement that does not, or an approver without
one, makes the row `FAIL` and names them. When all of that passes the row is `NOT BUILT`, and its reason
names the history half not built.

## 3. Result and exit

Every row `PASS`: exit 0. Any other row: refused with GB-673 (exit 1), whose message names each row that
did not pass and its outcome. Today rows 2 and 3 are always `NOT BUILT` and row 4 can at best be
`NOT BUILT`, so the check always refuses; that is the decision's rule that an eviction rebuild waits until every point is verified.

At a terminal the rows print as a table before the refusal. With `-o json` the refusal is the document.

## 4. The record

`--json` prints one object in canonical bytes (RFC 8785, `extract::canonical`) on stdout, for the import's
validation record and the privileged review page. The refusal still goes to stderr with its exit code.
`--json` with `-o json|yaml` is a usage error (GB-242).

```json
{"env":"zagros","mode":"eviction","passed":false,"rows":[{"outcome":"FAIL","reason":"GB-647: refused: ...","what":"release"},{"outcome":"NOT BUILT","reason":"...","what":"images"}],"schema":"goat-root-of-trust/v1"}
```

| Field | Value |
|---|---|
| `schema` | `goat-root-of-trust/v1` |
| `env`, `mode` | as given |
| `rows` | the six rows in order, each `{what, outcome, reason}`; empty in hygiene mode |
| `passed` | `true` only when every row is `PASS` (and in hygiene mode) |

## 5. The signed records

Rows 4 to 6 read records that people write and sign for this rebuild. Each is a JSON file, signed beside
it as `<FILE>.sig` with `ssh-keygen -Y sign -n <namespace> -f <key> <FILE>` by a person on
`goatnet_rebuild_approvers`, in the record kind's own namespace, so a signature made for one kind never
verifies as another. The check reads the record's bytes once, parses them, and verifies the signature
over those same bytes against the approvers' keys for the person the record names. It refuses a record
whose `schema` or `env` is not the expected one, whose `scope` (sites, in any order) or
`compromised_since` is not this run's, or whose `time` is not after `--compromised-since`: a record holds
only for the eviction it was made for, so a statement made for an earlier eviction of the same goatnet
never stands for a later one.

| Record (`schema`) | Namespace | Signed by (field) | Fields checked |
|---|---|---|---|
| `goat-rebuild-workstation/v1` | `goat-rebuild-workstation` | `operator` | `never_joined: true`; `media_sha256`, the installation media's SHA-256; `goatbuilder_sha256`, equal to the running goatbuilder's |
| `goat-rebuild-custody/v1` | `goat-rebuild-custody` | `custodian` | `ca_sha256`, the offline CA certificate's SHA-256; `never_on_host_in_scope: true`, or `rotated_at` after `compromised_since` |
| `goat-rebuild-token/v1` | `goat-rebuild-token` | `approver` | `token_not_used_in_scope: true`; one per approver |

Every record also carries `env`, `scope` (a list of sites), `compromised_since` and `time` (RFC 3339). For
example:

```json
{"schema":"goat-rebuild-workstation/v1","env":"zagros","scope":["zagros"],"compromised_since":"2026-01-01T00:00:00Z","operator":"ana","time":"2026-02-01T09:00:00Z","media_sha256":"<64 hex>","never_joined":true,"goatbuilder_sha256":"<64 hex>"}
```

Which media digests count as known-good is the operator's statement in this record; a declared list of
known-good media is designed, not built. Likewise `ca_sha256` is checked for its form only: comparing it
with a declared fingerprint of the goatnet's offline CA is designed, not built.

## 6. How extract and import will call it

Designed, not built. `goatbuilder extract --mode eviction` and `goatbuilder import --mode eviction` run
this check before reading anything and refuse while it refuses. The import writes the
`goat-root-of-trust/v1` object into its validation record, and the review page shows its rows. Both
calls wait for the `--mode` flag on `extract` and for `import` itself.
