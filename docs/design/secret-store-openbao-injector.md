# OpenBao injector in this repository: the first slice

**Status: designed, not built in this repository.** The OpenBao store's client-side-encrypting injector ([ADR 1212](../adr/1212-team-secrets-never-decryptable-on-the-server.md), its first shape) is built in a private overlay and measured there on synthetic values. This document is the plan for moving its client injector here, so that `GOAT_SECRET_STORE=openbao` resolves `bao://` references from a public checkout. The move waits on the two preconditions below.

| Field | Value |
|---|---|
| Canon | [ADR 1212](../adr/1212-team-secrets-never-decryptable-on-the-server.md) (R0; the two shapes; the operator's choice between them), [ADR 1186](../adr/1186-credentials-at-rest-are-references-only.md) (references only on disk), [ADR 1204](../adr/1204-declared-secrets-posture-and-zero-saas-quickstart.md) (the declared secrets posture; one injector per store) |
| In this repository now | `ops/scripts/with-secrets` (dispatches `bao://` references to `ops/secrets/openbao/run`), `ops/secrets/posture.py` (`doctor` row `secrets:openbao`), error X-SECRETS-004 (the injector is not on this checkout), `tests/test_secret_posture.py`, `tests/test_secrets_session.py` |
| Related | [secret-store-requirements.md](secret-store-requirements.md) (R0 to R11, S1 to S4), [pluggable-dependencies.md](pluggable-dependencies.md) (the `openbao` posture), [secrets-session.md](secrets-session.md) (the session token reaches the injector, not the command), [secret-store-vaultwarden.md](secret-store-vaultwarden.md) (ADR 1212's other shape) |
| Gate | [goatbuilder-v1-gate.md](goatbuilder-v1-gate.md), row "OpenBao injector" (Later) |

## Preconditions for the move

The code moves only when both of these hold. Until then, `with-secrets` keeps refusing `bao://` references on a public checkout with X-SECRETS-004, and nothing in this document is built here.

1. **A second person has reviewed the client-side encryption module** (`ops/secrets/openbao/cse.py` once moved). ADR 1212 requires the encryption layer to be "reviewed by someone who did not write it before the first real value is written". The review covers the read path this slice moves and the write path that stays behind (§3), because both share the envelope format.
2. **The operator has chosen OpenBao over Vaultwarden, and ADR 1212 is amended with the choice.** ADR 1212 builds both shapes and leaves the choice to the operator once both are measured. If the operator chooses Vaultwarden, this slice is not built, and the `openbao` posture's dispatch and doctor row are removed instead.

## 1. What the slice is

**Plain:** three files move into `ops/secrets/openbao/`: the injector that `with-secrets` already calls, the store client it reads through, and the read half of the client-side encryption. After the move, a person with a store login, a device key and a pinned partition key runs `ops/scripts/with-secrets <cmd>`, and each `bao://` reference in the environment reaches `<cmd>` as its value. The value is decrypted on the device, never by the server.

**Detail.** The files and what each does in this slice:

| File | Role in the slice | Moved whole or in part |
|---|---|---|
| `ops/secrets/openbao/run` | The injector: replaces each environment variable that holds a `bao://` reference with its value, then `exec`s the command | whole |
| `ops/secrets/openbao/baolib.py` | Reference parser, KV version 2 read client over HTTPS (Python standard library only), and the opt-in offline cache (values encrypted to the operator's own key) | whole; its write calls stay unused by the slice |
| `ops/secrets/openbao/cse.py` | Opens a partition's key on the device and decrypts each value | whole: the read path is exercised by the slice; the write path (`init`, `grant`, `revoke`, `rewrap`) moves with it because both share the envelope format, and is exercised by tests only |

`ops/secrets/openbao/bao-run` is not moved: it is the same program as `run`, and `run` is the only name this repository calls.

**Not in the slice.** These stay outside this repository until a later slice names them:

- **Store administration:** people and sign-in methods, partition policies and groups, partition key enrolment and grants, export, the migration from 1Password, revoking a person's tokens, server bootstrap. The offboarding driver already calls the revoke tool when it is present (`ops/scripts/offboard_driver.py`, plane `openbao`); that call is unchanged.
- **The encrypting writer for the new-site secret generator** (`GOAT_SECRET_STORE=openbao` in `ops/scripts/newsite-secret-store.py`).
- **Certificate and smart-card sign-in.** The slice reads a token that `bao login` or a secrets session already holds.
- **The server, its deployment and any instance's settings.**
- **Output masking (S4).** The injector `exec`s the command, so it does not see the command's output. S4 is not met by this slice.

## 2. Interfaces

### The injector

**Plain:** `with-secrets` calls `ops/secrets/openbao/run -- <cmd> [args…]` exactly as it does today; the contract below is what the moved file must keep.

| Item | Contract |
|---|---|
| Invocation | `ops/secrets/openbao/run -- <cmd> [args…]`, from `ops/scripts/with-secrets` when the environment holds `bao://` references, inside the chain `op run -- <bao run> -- <bw run> -- env -u <session vars> <command>` ([secrets-session.md](secrets-session.md)) |
| Reference grammar | `bao://<mount>/<partition>/<path…>/<field>`: characters `[A-Za-z0-9:/_.@%+-]`, at least three non-empty segments after the scheme; the partition is the first segment of the path. The prefix is `GOAT_SECRET_REF_PREFIX` (default `bao://`), as `ops/secrets/posture.py` already declares (`DEFAULT_PREFIX`) |
| No references | `exec`s the command unchanged |
| Success | `exec`s the command with each reference replaced by its value in the command's environment only. The exit code is the command's |
| Exit 2 | usage error (no `--`, no command) |
| Exit 1 | a reference did not resolve. One unresolved reference stops the whole run; the command does not start |
| Exit 127 | the command could not be executed |
| Messages | on stderr, `run: <message>`; never a value, never a decrypted key |
| Values | in no file, no command line and not in the calling shell: they travel only in HTTP response bodies, pipes to `age`, and the environment of the `exec`ed process |
| Token | read by the injector and removed from the command's environment, with `BAO_ADDR` and `BAO_CACERT`: the token reaches the injector, not the command (the rule [secrets-session.md](secrets-session.md) states for every store) |
| Plaintext on the server | refused: a stored value that is not a client-side envelope stops the run with exit 1 and names the reference. R0 holds only if every value the injector accepts was encrypted on a device |

### Environment the injector reads

| Variable | Meaning | Default |
|---|---|---|
| `BAO_ADDR` | the store's address (its certificate-only edge, [pluggable-dependencies.md](pluggable-dependencies.md)) | none: required |
| `BAO_TOKEN` or the file `BAO_TOKEN_PATH` | the store token | `~/.vault-token` |
| `BAO_CACERT` | the store's CA certificate | none: required |
| `GOAT_SECRET_IDENTITY` | the device key that opens partition keys: an age identity, an age YubiKey plugin identity, or, for a machine, its SSH Ed25519 host key | `~/.config/goat/secret-identity.txt` |
| `GOAT_SECRET_KEY_PINS` | each partition's public key, pinned on the device; a partition whose served key differs from its pin is refused | `~/.config/goat/partition-keys.yaml` |
| `GOAT_SECRET_CACHE` | turns on the offline cache (S1), off by default; the cache answers only when the store is unreachable, never after a denial | off |
| `GOAT_SECRET_PARALLEL` | how many paths are fetched at once | 32 |

`VAULT_ADDR`, `VAULT_TOKEN` and `VAULT_CACERT` are read when the `BAO_` names are unset.

### How a value is resolved

1. Parse every reference; group them by path and by partition.
2. Fetch each path and each partition's key record (`<partition>/_identity`) from KV version 2. A denial (HTTP 403) stops the run. A missing path or field stops the run.
3. Open each partition's key once: decrypt the key record with the device key (`age -d`), derive its public key (`age-keygen -y`), and compare it with the record's public key and with the device's pin. The partition's private key reaches `age` over a pipe and never touches disk.
4. Decrypt each value with the partition key (`age -d`).
5. `exec` the command.

### Dependencies

`age` and `age-keygen` on `PATH` (and `age-plugin-yubikey` for a YubiKey identity); Python 3 standard library only.

### What changes in files already here

| File | Change in the code slice |
|---|---|
| `ops/scripts/with-secrets` | none to the dispatch: it already `exec`s `ops/secrets/openbao/run` |
| `ops/secrets/posture.py` | the `secrets:openbao` rows check, in addition to the injector being present: `age` and `age-keygen` on `PATH`, the device key file, the pin file, `BAO_CACERT` exists, `BAO_ADDR` set |
| `ops/errors/catalog.yaml` | X-SECRETS-004 stays for a checkout without the injector; the injector's own refusals (unresolved reference, denial, pin mismatch, plaintext value) get X-SECRETS codes, allocated in the code change |
| `tests/test_secret_posture.py` | the cases that expect the injector to be absent (`ops/secrets/openbao/run` not on the checkout) run against a tree without it |

## 3. Tests

**Plain:** every test in the slice runs offline in CI against an in-process stand-in for the store's HTTP interface, plus one end-to-end test against a local OpenBao development server. No test contacts an outside host, and every value and key is synthetic.

**The injector's contract**, against the stand-in store:

| Test | Passes when |
|---|---|
| reference grammar | malformed references are refused before any fetch |
| values reach the command's environment only | the command sees each value; the calling shell, the command line (`ps`) and the disk do not |
| one bad reference stops the run | the command does not start; exit 1 |
| a denial is final | a 403 stops the run and the cache is not consulted |
| no references | the command runs unchanged |
| the token does not reach the command | `BAO_TOKEN`, `BAO_ADDR` and `BAO_CACERT` are absent from the command's environment |
| plaintext on the server is refused | a stored value that is not an envelope stops the run, naming the reference |

**Client-side encryption (R0)**, against the stand-in store:

| Test | Passes when |
|---|---|
| the server holds no readable value | after a write through the test writer, the stand-in's stored bytes contain neither the value nor the partition's private key |
| a reader without the partition's grant reads nothing | resolution fails for a device key that is not a recipient |
| a swapped public key is refused | a key record whose public key differs from the pin stops the run |
| a recipient line added on the server is refused | a key record changed on the server, not by a member's device, stops the run |
| a revoked reader reads nothing after the rotation | the revoked device key opens neither the new partition key nor values written after it |
| the partition key never touches disk | no file under the test's home or temporary directory holds it during a run |
| a machine reads with its SSH host key | an SSH Ed25519 identity resolves a reference granted to that machine |

**Offline cache (S1)**, against the stand-in store: the cache answers when the store is unreachable and only then; it is off by default; cached entries are envelopes encrypted to the operator's key.

**End to end**: `with-secrets` with one `bao://` reference against `bao server -dev` on 127.0.0.1, a pinned OpenBao release checked by sha256, a synthetic partition and a synthetic value: the command prints a digest of the value it received, and the test compares digests.

**Repository rules**: the moved files carry no deployment names (the leak gate scans them on push), and the doctor rows of §2 are tested in `tests/test_secret_posture.py`.

## 4. What "done" means for the code slice

The slice is built when, on `main`: the three files are in `ops/secrets/openbao/`, every test in §3 passes in CI, `goatbuilder doctor` shows the `secrets:openbao` rows passing on a machine set up for the store, and the gate row "OpenBao injector" names the change. It is measured when one run with a real store login resolves one synthetic reference through `with-secrets` on a public checkout and the record names the run.
