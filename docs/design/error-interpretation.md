# Error interpretation — every error goat and goatbuilder print says what happened, why, and what to do

| Field | Value |
|---|---|
| Status | **Built** (2026-10-28): the catalog, the shared crate, `goat explain` and `goatbuilder explain`, both binaries' top-level error paths, the CI gate and the generated reference. The semantic layer is **designed, not built**; its first step, measuring the three built layers' miss rate on a labelled corpus, is **designed, not built** (§"The fourth layer") |
| Decision | [ADR 1199](../adr/1199-one-error-catalog-interpreted-by-both-clis.md) |
| Sources | `ops/errors/catalog.yaml` (the catalog) · `crates/goat-errors/` (the crate) · `crates/goat-cli/src/cmd/explain.rs`, `crates/goatbuilder/src/main.rs` (the verbs and the error paths) · `ops/ci/check-error-catalog.py` + `.github/workflows/error-catalog.yml` (the gate) · [`docs/reference/errors.md`](../reference/errors.md) (hand-written index) and one page per code under `docs/reference/errors/` (generated) |
| Audience | platform admins and operators who read the errors; anyone adding an error to either binary |

## What this is

An operator who sees an error from `goat` or `goatbuilder` must be able to act on it without asking anyone. Every error either binary prints therefore carries four things: what happened, the likely cause, what to do (a command where one exists), and where to read more. Errors that come from a tool the binary called — ansible, ssh, op, aws-vault, git, gh, cosign, docker, netbird — are carried through and interpreted the same way, because the words an operator is left with are often that tool's, not ours.

One catalog holds all of it: `ops/errors/catalog.yaml` and one file per code under `ops/errors/catalog.d/` (ADR 1281), compiled into both binaries at build time so `goat explain` and `goatbuilder explain` work offline and on a machine with no checkout. Adding an error is one new file, `ops/errors/catalog.d/<CODE>.yaml`, and nothing else.

## What the operator sees

A refusal from either binary prints its own line in the words it always had, then — at a terminal — the interpretation. For a goatbuilder deploy whose play failed on a host because SSH refused the key:

```
goatbuilder: deploy FAILED — log /var/folders/…/goat-deploy-netvis-zagros_dev_hosts-20261028T073148Z.log
  [matched: zagros_dev_hosts | UNREACHABLE! => {"msg": "Failed to connect to the host via ssh: … Permission denied (publickey)."}]
  X-SSH-001 — the host refused the key
    what: the connection reached the host and SSH rejected every key offered.
    why:  your public key is not on the host's operator user (ssh-key-self-service)
          the wrong user (hosts take `goat`)
          the key is not loaded in the agent
    fix:  ssh -v goat@<host> true 2>&1 | grep -i 'offering\|denied'
          goat admin ssh-key …   (register the key through the goatnet)
    read: docs/design/ssh-key-self-service.md
  [matched: … UNREACHABLE! …]
  X-ANSIBLE-001 — a host was unreachable
    …
  [code]
  GB-029 — the play failed on a group
    what: ansible-playbook exited non-zero for the group; the log path is in the row.
    …
```

The order is innermost first: the tool's own words before the goat verb that carried them, so the first fix printed is the one closest to the cause.

The interpretation goes under the error on stderr when stderr is a terminal; a captured run (a log file, a CI step, a parity gate, a golden test) keeps the one-line error it always had, plus `(GB-029 — goatbuilder explain GB-029)` when the error carries a code. `GOAT_EXPLAIN=1` prints it always, `GOAT_EXPLAIN=0` never. `-o json` and `-o yaml` on goatbuilder always carry the full interpretation on stdout (`goatbuilder.error/v1`: `error`, `code`, `interpretation`), with the one-line error on stderr.

The same interpretation is available on demand, for any text, from either binary:

```
goat explain E_OFF_MESH                 # one code
goatbuilder explain gb-7                # codes in any form: gb-7, GB-007, x-ssh-1, profile-missing
goat explain "Permission denied (publickey)"
pbpaste | goatbuilder explain -         # any pasted error text, from stdin
goat explain --list                     # every code the catalog knows
goat explain -o json …  /  goat explain --json …
```

When nothing in the catalog matches, the binary says so and names the one thing to do: `goat explain --report -` (or `goatbuilder explain --report -`) writes the text and its interpretation to `~/.goat/error-reports/<program>-<stamp>.txt`, a file to share so the catalog can grow. The three nearest catalog entries are printed with that line when any score above the threshold.

## The catalog

One entry per error. The fields:

| Field | Holds |
|---|---|
| `code` | stable: `E_*` is goat's own namespace (unchanged, from `crates/goat-cli/src/errors.rs`), `GB-NNN` goatbuilder's, `X-<TOOL>-NNN` a tool either binary calls |
| `tool` | who prints it: `goat`, `goatbuilder`, or the tool (`ansible`, `ssh`, `op`, `aws`, `git`, `gh`, `cosign`, `docker`, `netbird`, `http`, `dns`, `tls`, `python`) |
| `title` | the claim, in the words an operator uses |
| `what` | what happened |
| `causes` | likely reasons, most likely first |
| `fixes` | what to do; commands where a command exists |
| `fixes_before_goatnet` | optional: what to do instead when the step ran before the goatnet existed (standup's phases 1 to 12 and its background steps), for an entry whose `fixes` need a goatnet. A failed phase's interpreted row offers these there (`explain_phase::before_goatnet`), and `explain` prints them under their own label |
| `read` | a path in this repository to read more; the gate checks it exists. It never names a document that only a deployment's overlay or a sibling repository holds, because the catalog ships in one build for every deployment |
| `exit` | the exit code the binary returns (goat and goatbuilder codes only) |
| `matches` | regular expressions over the whole text of an error, for errors that arrive as text; any one matching is a hit |
| `retired` | `"<release tag>: <why>"` for a code no binary raises any more: the tag of the release that stopped raising it, `goatbuilder/vX.Y.Z` or `goat-cli-vX.Y.Z` (ADR 1228's form), such as `retired: "goatbuilder/v0.6.0: standup reads the site from the plan"`. A code a release printed is never deleted and never given another meaning, because logs, run records and pasted output keep it and `explain` must still answer for it with the meaning it had. A retired entry stays in the catalog, and only a retired entry may change its title |

The catalog is the lexical data store ADR 1199 requires: expandable by a YAML block, read by both binaries, no code to change for a new pattern.

**Where entries live (built).** `ops/errors/catalog.yaml` holds the schema and every entry written before ADR 1281; those entries stay there and are edited there. Every code added since is one file, `ops/errors/catalog.d/<CODE>.yaml`, named for its code and holding that one entry as a mapping with the fields above. Codes are handed out in sequence, so when every new entry was appended to the one file, any two pull requests that each added a code appended at the same place and conflicted; two new files never do. The two are one catalog: `crates/goat-errors/build.rs` embeds every per-code file beside `catalog.yaml`, and the Python gates read both through `ops/errors/catalog_files.py`. Moving an old entry into its own file is allowed and changes nothing a binary prints. `ops/ci/check-error-catalog.py` holds it to the contract (§"The gate").

## How a text is interpreted

`goat_errors::interpret(text)` runs three matchers in order over the **whole** text, not its first line, and returns every hit:

| Layer | Finds | How |
|---|---|---|
| **code** | the codes the text carries | `\b(GB-\d{3}\|X-[A-Z]+-\d{3}\|E_[A-Z][A-Z_]+)\b` anywhere in the text; each resolves to its entry. A goatbuilder refusal is a `goat_errors::Coded` error whose code the binary reads back directly (`interpret_coded`); its message stays in the script's own words, which the parity gates compare, and every `GB-` entry carries a `matches:` pattern for those words, so the same message pasted from a log is recognised by the pattern layer |
| **pattern** | entries whose `matches:` regex hits anywhere in the text | every pattern of every entry is tried; a passthrough error (a goat line carrying an ansible line carrying an ssh line) yields a hit per layer of it |
| **lexical** | the nearest entries when no code and no pattern matched | IDF-weighted overlap between the text's word set and each entry's (title, what, tool, causes, pattern literals): the weight of the shared words over the weight of the text's words, threshold 0.45 and at least two shared words, at most three entries, ties by code. Deterministic; no model |

Hits are ordered innermost first: external tools' entries before goat's or goatbuilder's own, and within a group by where the evidence sits in the text. An interpretation is `unrecognised` when the first two layers found nothing; its hits, if any, are the lexical neighbours.

The interface is one trait, `Matcher { fn find(&self, cat, text) -> Vec<Hit> }`, with the three implementations above.

### The fourth layer

A semantic matcher (an embedding model with a vector index) would implement the same trait and sit after the lexical layer. It is deferred (ADR 1199): a shipped embedding model adds tens of megabytes to two binaries that run on islanded sites, its answers are not reproducible between versions, and every error either binary can meet today comes from its own code or from a fixed set of tools whose words are known and catalogued. What would bring it in is a measured miss rate: `explain --report` files that keep arriving for texts the lexical layer missed. Until then, each such file becomes a catalog entry.

The work comes in two steps. The first measures the miss rate and needs no model; the second, the semantic layer itself, is built only if that measurement calls for it, under an ADR that amends ADR 1199.

#### Step 1: the miss-rate measurement (designed, not built)

A labelled set of real error texts is run through the three built layers on every change to the catalog or the crate, and the outcome of each text is kept in the repository. The share of labelled texts the three layers miss is the miss rate ADR 1199 names, measured the same way every time, so the decision to build the semantic layer rests on it. Step 1 adds no dependency to `crates/goat-errors` and changes nothing either binary prints.

**The corpus.** One file per case, `ops/errors/corpus/<id>.yaml`, one file each for the same reason as `ops/errors/catalog.d/` (two pull requests that each add a case never conflict):

| Field | Holds |
|---|---|
| `id` | the file's name without `.yaml`; lower case, digits and `-` |
| `source` | where the text came from: `report` (an `explain --report` file), `run` (a run record or CI log) or `test` (a message the crate's tests already use) |
| `text` | the error text as the operator saw it, as a block scalar. Host names, addresses, user names and paths that name a deployment are replaced with placeholders (`<host>`, `<addr>`, `<user>`) before it is committed; the leak gate scans the directory as it scans every public file |
| `expect` | the codes a correct interpretation includes, innermost first. An empty list means no catalog entry applies and the interpretation must read unrecognised |

`ops/errors/report-to-case.py <report.txt>` writes a case from an `explain --report` file: the report's `## text` section as `text`, `source: report` and an empty `expect`, for a person to label before it is committed.

**The evaluation.** The crate gains one function and its types, used by a test and an example, never by either binary:

```rust
pub struct Case { pub id: String, pub text: String, pub expect: Vec<String> }

pub enum Outcome {
    Recognised,            // every expected code is a code-layer or pattern-layer hit
    Lexical,               // every expected code is found, at least one only as a lexical neighbour
    Missed,                // an expected code is not among the hits
    UnrecognisedAsExpected, // expect is empty and the interpretation is unrecognised
    FalseHit,              // expect is empty and the code or pattern layer hit
}

pub fn evaluate(cat: &Catalog, cases: &[Case]) -> Evaluation;
// Evaluation { schema: "goat-errors.evaluation/v1", catalog: <catalog schema>,
//              cases: [{ id, outcome, hits: [code] }] sorted by id,
//              counts: { recognised, lexical, missed, unrecognised_as_expected, false_hit } }
```

The miss rate is `missed` over the cases with a non-empty `expect`. `lexical` is counted apart: those texts were found, by the guess layer. `cargo run -q -p goat-errors --example evaluate -- ops/errors/corpus` prints the evaluation as JSON.

**The record.** `ops/errors/corpus/evaluation.json` is the evaluation at the current catalog, committed, and a crate test fails when it differs from what `evaluate` returns. A pull request that adds a catalog entry or a case therefore shows, in its diff, which cases it moved. A case recorded `recognised` may not become anything else. The base it is compared with is `ops/errors/corpus/evaluation.json` at the commit where the branch leaves `main` (`git merge-base HEAD origin/main`), read with `git show`, as `check-error-codes-kept.py` reads the last release; `ops/ci/check-error-catalog.py` refuses a case that reads `recognised` there and anything else in the tree, so rewriting the committed file in the same pull request does not hide the change. A case new in the branch has no base and passes.

**The seed.** The texts the crate's tests already prove (the passthrough deploy failure, the `op run` malformed reference, the SSH paraphrase, the nonsense text), each with the outcome those tests assert, and every `explain --report` file sent in from then on.

**The gate.** `ops/ci/check-error-catalog.py` also checks the corpus: every file holds one case named for its `id`; every `expect` code is in the catalog (a retired code is allowed, since a report may carry one); `ops/errors/corpus/**` joins the workflow's paths.

**Tests (step 1):**

| Test | Proves |
|---|---|
| a case whose words a `matches:` pattern catches | `Recognised` |
| the SSH paraphrase with no pattern, `expect: [X-SSH-001]` | `Lexical` |
| a case labelled with a code whose words are not in the text and that no layer finds | `Missed`, and it counts toward the miss rate |
| the nonsense text with `expect: []`; a text a pattern catches with `expect: []` | `UnrecognisedAsExpected`; `FalseHit` |
| the passthrough failure, `expect: [X-SSH-001, X-ANSIBLE-001, GB-029]` | `Recognised` with the hits innermost first |
| `evaluate` run twice on the same corpus | byte-identical JSON, cases sorted by id |
| the committed `evaluation.json` against `evaluate` | equal, else the test names the cases that differ |
| a case `recognised` in `evaluation.json` at the merge base with `main` that the branch makes `missed`, with the committed file rewritten to match | refused by the gate, naming the case; a case added in the branch passes |
| the gate on a case with an unknown code, a file not named for its id, two files with one id | each refused with the file named |
| `crates/goat-errors/Cargo.toml` `[dependencies]` and the output of both binaries' golden tests | unchanged |

#### Step 2: what the semantic layer decides before it is built (designed, not built)

The ADR that brings the layer in starts from step 1's evaluation and decides these, each of which the current design leaves open:

| Question | What the current design fixes, and what it leaves open |
|---|---|
| When it runs | After the lexical layer, as the trait's comment says. Open: whether it runs only when the code and pattern layers found nothing, as the lexical layer does (`interpret_with` calls `Lexical` only when `unrecognised`), or also beside the lexical layer's neighbours |
| What its hits are | A guess, like a lexical neighbour: `unrecognised` stays true. `goat`'s hint path drops lexical hits (`crates/goat-cli/src/cmd/explain.rs`, the `retain` that filters `Layer::Lexical`); a semantic hit needs the same rule. Open: a `semantic` value of `Layer` in `goat-errors.interpretation/v1`, or a new schema version |
| How the model is delivered | ADR 1199 compiles the catalog into both binaries so `explain` works offline, and rejects a third interpreter binary. A model in both binaries is the size this design defers. Open: a cargo feature off by default, a model file installed beside the binary, or both binaries carrying it |
| How its answers stay reproducible | The lexical layer is deterministic and its threshold is a crate test. Open: the model pinned by digest (as `ops/upstream/deps/` pins other upstream artefacts), the catalog's vectors built at build time, and step 1's `evaluation.json` regenerated per model version, so a model change shows as a diff in the cases it moved |
| The bar to build it | A miss rate from step 1 that new catalog entries do not close. The number is the ADR's to set |
| Languages | Entries' prose is localized; codes, fixes and the English catalog are the arbiter (`docs/design/goat-cli-i18n.md`). Embeddings are made from the English entries, as the lexical layer reads them |

## Where the binaries call it

| Place | What it does |
|---|---|
| `goatbuilder` top-level error path (`crates/goatbuilder/src/main.rs`) | prints `goatbuilder: <message>` then, at a terminal or with `GOAT_EXPLAIN=1`, the interpretation (else the one-line `(GB-NNN — goatbuilder explain GB-NNN)` hint); `-o json\|yaml` keeps the message line and, for a coded error, the hint line on stderr, so a log of stderr alone names the code (gate row C5), and prints `{schema: goatbuilder.error/v1, error, code, interpretation}` on stdout, where every report goes; the exit code is the coded entry's `exit`, else 2 |
| goatbuilder refusal sites (`push.rs`, `release.rs`, `rollback.rs`, `fastlane.rs`, `verbs.rs`, `converger.rs`, `config.rs`, `pins.rs`, `promote.rs`, `main.rs`) | `Err(goat_errors::coded("GB-NNN", message))`: 54 sites, every `bail`/`anyhow!` that was a refusal; promote's `die()` codes every graduation refusal GB-033 in one place |
| `goatbuilder doctor` | rows that name what a run needs on this machine before anything is cut — each either a FAIL with the exact fix or, for a check that was not run, a `skip` that says so, from the blockers two operators' first releases met (none of them the candidate): `secrets:op-session` (`op whoami`) and `tool:aws-vault` (`aws-vault exec <profile> --no-session -- aws sts get-caller-identity`, naming `AWS_VAULT_KEYCHAIN_NAME` when the environment sets it, and the line that unsets it) -- both of which read a credential, so they run only under `--credentials` and otherwise read as *not checked*, counted apart and never a pass, since unlocking a credential store asks a person for a password, `tool:crane` (rc.sh resolves digests with crane and discards its error, so a missing crane read as "image not found"), `tool:goat-contexts:<goatnet>` (for every runner with `goat_via: ""`, the sponsor context its values file names, `goat_sponsor_context`, exists under `~/.goat/contexts` with an `onboard_endpoint`, else onboarding calls go to the portal and answer 405); and the two below. `env:op-refs` scans the environment for `op://` values with fewer than vault/item/field and names the variable and the way around it (`env -u <VAR> op run …`), because `op run` validates every such variable, not only the env-file, and refuses the whole run; `tool:live-rows` checks the console e2e suite's `node_modules`, a Playwright that answers and a chromium in its browsers directory, because the live acceptance rows run `ops/scripts/onboard-intake-smoke.sh` from the laptop and exit 2 there without them, which reads as a failure on the goatnet (catalog `X-SMOKE-001`; the fix is the suite's own install line). Only a release runs those rows, so without `--browser-tests` a missing toolchain is a passing row with its fix, printed as a note, and with `--browser-tests` it is a FAIL (built). The `checkout` row passes an assembled tree on its detached HEAD when the tree's `.goat-assembled` marker names the goatcore commit at HEAD, and names what the marker records, trusting the marker as `rc.sh` and `release` do; it fails on `goatcore_ref=local` or a `-dirty` overlay commit (which the deploy's fresh-source check refuses, GB-064), and passes with a note when the marker names no overlay checkout with an `assemble.sh` (`release` and `rc.sh` refuse that, GB-009; a deploy finds the overlay through `GOAT_OVERLAY_DIR`); without the marker a detached HEAD fails as F-586 (built) |
| `goat` top-level error path (`crates/goat-cli/src/main.rs`, `report_anyhow`) | a `GoatError` renders as before (`error:` / `help:` / `code:`) and then, at a terminal or with `GOAT_EXPLAIN=1`, any tool's words its hint carried are interpreted; every other error prints `error: <message>` then, under the same rule, what the catalog knows about it. Captured output is unchanged, so the `trycmd` golden tests hold |
| `goat explain`, `goatbuilder explain` | the verb: a code, or text, or `-` for stdin; `--list`; `--report`; machine output (`--json` on goat, `-o json\|yaml` on goatbuilder) |

The goat `E_*` namespace, its exit codes and `docs/design/goat-cli-error-codes.md` are unchanged; the catalog carries the same codes with the same exit codes, and the gate refuses a drift between the two.

## The gate

**Built:** the bare-HTTP-arm ratchet recognizes both `Http { status }` and
the current `Http { status, .. }` shape. It excludes constructors, quoted text,
line comments and explicit pairs handling `HttpWithBody` as well. Missing or
empty Rust source is refused. The check remains line-oriented; its self-test
exercises both refusal shapes and the allowed paired fallback. Existing
command migrations remain subject to the per-file baselines.

`ops/ci/check-error-catalog.py` (workflow `error-catalog.yml`, on any change to the catalog, the crate, the citing code, the codes doc or the reference):

- every file under `ops/errors/catalog.d/` holds one entry and is named for its code; a code appears once across `catalog.yaml` and those files
- every entry has `code`, `tool`, `title`, `what`, at least one cause and one fix, and a `read` path that exists; codes are unique and shaped; goat and goatbuilder codes carry `exit`
- every `matches:` pattern compiles (Python `re`; the crate's own tests compile them with the Rust engine, which is authoritative)
- every code a binary cites in Rust exists in the catalog; every `#[error("E_…")]` variant in `errors.rs` exists in the catalog
- every row of `docs/design/goat-cli-error-codes.md` is in the catalog with the same exit code, and every `E_*` entry has a row there
- `docs/reference/errors.md` is a hand-written index and lists no codes; `--write` leaves it alone. A generated table of every code there gained a row from every pull request that added a code, at the same place, so any two such pull requests conflicted. `--table` prints that table to stdout instead (built)
- `docs/reference/errors/<CODE>.md` exists for every code and equals what `--write` renders for it, and the directory holds no page for a code the catalog does not have
- a `retired` mark, where there is one, names a release tag and a reason: `^(goatbuilder/v|goat-cli-v)\d+\.\d+\.\d+: .+`

`ops/ci/check-error-codes-kept.py` (same workflow; gate row A5) holds the catalog to the last release: it reads the catalog (`ops/errors/catalog.yaml` and, where the release has them, its `catalog.d/` files) at the last release of each binary that prints these codes, the newest `goatbuilder/v<x.y.z>` and `goat-cli-v<x.y.z>` tags reachable from HEAD (highest version, pre-releases excluded), with `git show`, never the network, and fails when a code of such a release is absent from the tree's catalog, or its title has changed and its entry carries no `retired` mark. A new code passes, a retired one passes whatever its title, and rewording `what`, `causes` or `fixes` passes: the title is the code's meaning. A pre-release tag (`-rc.N`) is not a release.

The crate's tests prove the three layers on real messages: a passthrough deploy failure (goatbuilder → ansible → ssh) reports all three codes with the ssh entry first; the `op run` malformed-reference stderr resolves to `X-OP-002`; a paraphrase with no pattern resolves lexically to `X-SSH-001`; nonsense is unrecognised with no hit.

## Adding an error

1. Add the entry as its own file, `ops/errors/catalog.d/<CODE>.yaml` (see that directory's README). For a tool's error, put the exact words it prints in `matches:` (quote the stderr; keep the pattern literal).
2. If a binary should emit the code itself, cite it: `Err(goat_errors::coded("GB-032", …))` in goatbuilder; a `GoatError` variant plus a row in `goat-cli-error-codes.md` in goat.
3. `python3 ops/ci/check-error-catalog.py --write` regenerates the code's page; `cargo test -p goat-errors` compiles the patterns.

## Hosting the reference

`docs/reference/errors.md` is a hand-written index that points at the pages and lists no codes; one page per code is generated in this repository, `docs/reference/errors/<CODE>.md` (for example [`GB-064`](../reference/errors/GB-064.md)). A code's page is titled with the code and the entry's title and carries what it means, why it happens, what to do and where to read more, so a search for a code finds a page about that code alone (built). The operator-facing book (`docs/goat-cli-book/`, served at `docs.<site>`) is translated into 29 languages under a currency gate, so a chapter there is a translation campaign, not a file copy; the reference goes into the book's Troubleshooting chapter as a link in the next book release, and the book's generated `reference.md` carries `goat explain`'s own help already.
