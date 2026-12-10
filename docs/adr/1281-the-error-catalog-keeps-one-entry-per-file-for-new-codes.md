# ADR 1281 — The error catalog keeps each new code in a file of its own, so pull requests that add codes do not conflict

| Field | Value |
|---|---|
| Status | Accepted (2026-12-02); built in the pull request that adds this record |
| Date | 2026-12-02 |
| Deciders | operator |
| Repo scope | goat core (`ops/errors/`, `crates/goat-errors`) |
| Amends | [ADR 1199](1199-one-error-catalog-interpreted-by-both-clis.md): its catalog is still one catalog, now stored as `ops/errors/catalog.yaml` plus one file per code under `ops/errors/catalog.d/` |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1228](1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) (its surfaces table names `ops/errors/catalog.yaml` for `GB-nnn` codes; the rule there is unchanged and holds across both forms) · [`error-interpretation.md`](../design/error-interpretation.md) (the design) · [`ops/errors/catalog.d/README.md`](../../ops/errors/catalog.d/README.md) |

## TL;DR (for a layperson)

Every error goat and goatbuilder can print is described in one catalog. Until now the catalog was a single file, and every change that added an error added it at the end of that file. Two changes made at the same time both edited the end of the file, so whichever landed second had to be reworked by hand and tested again, and this repeated for every change waiting behind it. From now on each new error is a small file of its own. Two changes add two different files and never collide. The binaries and the checks read the old file and the new files together, so nothing an operator sees changes.

## Context

ADR 1199 put every error into one catalog, `ops/errors/catalog.yaml`, compiled into both binaries by `crates/goat-errors`. Error codes are handed out in sequence (`GB-468`, then `GB-469`), so a new entry always goes at the end of its section, which is the end of the file. Any two pull requests that each add a code therefore change the same lines, and git reports a conflict. Each merge to main put every other open pull request that added a code into conflict, and each one then had to be resolved by hand and run through CI again. The catalog was among the files main changed most often.

Ordering entries differently does not help: with codes handed out in sequence, two new codes are always next to each other in any order of the file.

## Decision

- The catalog is still one catalog (ADR 1199). It is stored as `ops/errors/catalog.yaml`, which holds the schema and every entry written before this record, plus one file per code under `ops/errors/catalog.d/`.
- A new code is a new file, `ops/errors/catalog.d/<CODE>.yaml`, holding that one entry as a YAML mapping with the same fields. The file is named for its code.
- Existing entries stay in `catalog.yaml` and are edited there. Moving one into its own file is allowed and changes nothing a binary prints.
- `crates/goat-errors/build.rs` embeds every per-code file beside `catalog.yaml`, and the crate parses them as one catalog. A file named for another code, or a code that appears twice across the two forms, is refused.
- Every Python reader loads the catalog through `ops/errors/catalog_files.py`. `ops/ci/check-error-catalog.py` refuses a misnamed or empty per-code file and a duplicate code. `ops/ci/check-error-codes-kept.py` reads both forms at each release tag and in the tree, so a code released in either form is still held to ADR 1228's rule: never removed, title unchanged unless retired.

## Alternatives considered

- **Keep one file and sort entries by code.** Codes are handed out in sequence, so two new codes are adjacent in any sort order and still conflict.
- **Mark the file `merge=union` in `.gitattributes`.** The setting applies only to merges run with a local git. It does not affect GitHub's mergeability check or its merge button. On an edit to an existing entry it can splice both sides into YAML that does not parse.
- **Move every existing entry into its own file now.** This changes about 430 entries in one pull request and conflicts with every open pull request that edits one. It is allowed later, an entry at a time, and is not needed to stop new conflicts.

## Consequences

**Positive.** Two pull requests that each add a code touch different files and merge without a conflict. Each code's page, `docs/reference/errors/<CODE>.md`, is already a file of its own, so adding a code no longer edits any shared line.

**Negative.** The catalog is in two forms until old entries move, so a reader of the source looks in two places. `catalog_files.py` and the crate's `parse_files` are the only places that join them. A tool outside this repository that read `catalog.yaml` alone sees only the entries written before this record.

## Assessor view (SCA-R)

No control boundary moves. The catalog stays compiled into the binaries at build time from files in the reviewed tree (CM-2, CM-3). The gate that refuses a removed or redefined code reads both forms, at each release and in the tree, so audit records that cite a code keep the meaning they were written with (AU-3, SI-11). No waiver is needed.

## Trigger conditions for revisit

- Every entry has moved into `catalog.d/`: `catalog.yaml` then holds only the schema, and a later record can retire the file.
- A reader outside this repository needs the catalog as one file: build it from both forms as a release artifact, not in the tree.
