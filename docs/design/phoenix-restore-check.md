# Phoenix restore check: `goatbuilder restore-check`

| Field | Value |
|---|---|
| Status | **Built in part.** `goatbuilder restore-check <PATH> --kind files|postgres` (`crates/goatbuilder/src/restore_check.rs`) is built: the file walk and every refused kind for object and file stores, the check of a pg_dump archive's listing, the refusal (GB-674) and the `goat-restore-check/v1` record. Unit-tested on generated trees and on `pg_restore --list` text; not measured on a real restore. **Designed, not built:** checking a pgBackRest (physical) backup, and the calls from each restore design and from `import` in eviction mode. It builds decision 9 of [ADR 1319](../adr/INDEX.md) |
| Companions | `goatbuilder rebuild-check`, the root-of-trust check of decision 8 that runs before the rebuild starts; [`phoenix-import.md`](phoenix-import.md) (the import and its validation record) |
| Audience | Whoever writes or runs a restore during an eviction rebuild, and whoever wires the check into a restore design |

## 1. What the check is

In an eviction rebuild, application data, audit records and other stores come back, if at all, through
their own restore designs (ADR 1237 D6). A restore is the other path by which material from the
compromised site can reach the rebuilt one: identity returns only through the comb, and code only through
the release path, so a restore that carried either would bypass both. ADR 1319 decision 9 therefore
requires each restore to pass a check that it holds data only before it is loaded.

```
goatbuilder restore-check <PATH> --kind files|postgres [--json]
```

`<PATH>` is the restored directory, staged before it is loaded, or one file. An archive is unpacked into a
directory first and the directory is checked. The verb reads only.

## 2. What is refused (`--kind files`)

Every entry under `<PATH>` is visited in name order. Each entry that is not data is refused with its path
relative to `<PATH>` and the reason. Content is read in 64 KiB chunks, so a file of any size is checked
in constant memory.

| Refused | How it is recognised |
|---|---|
| Executables | an ELF, Mach-O or PE header at the start of the file; any executable mode bit |
| Scripts | a `#!` line at the start of the file |
| Objects that run code when loaded | a Python pickle (protocol 2 to 5) or Java serialization header at the start of the file |
| Private keys | `-----BEGIN … PRIVATE KEY-----` anywhere in the file (PEM, PKCS#8, OpenSSH) |
| Certificates | `-----BEGIN … CERTIFICATE-----` anywhere; an OpenSSH certificate type (`*-cert-v01@openssh.com`) |
| SSH keys and `authorized_keys` | a file named `authorized_keys` or `authorized_keys2`; an SSH public key (`ssh-ed25519 AAAA…`, `ecdsa-sha2-*`, `sk-*`, `ssh-rsa`) anywhere |
| Container images | an `oci-layout` file; a tar archive (a `docker save` image is one) |
| Other archives | tar, zip, xz, zstd, 7z, bzip2: not looked inside, so refused; unpack them and check again. gzip is read through, and its content is checked as the file |
| systemd units | a file named with a unit suffix (`.service`, `.socket`, `.timer`, `.path`, `.mount`, `.automount`, `.swap`, `.target`, `.slice`, `.scope`); an `Exec…=` line (`ExecStart`, `ExecStartPre`, `ExecStartPost`, `ExecCondition`, `ExecStop`, `ExecStopPost`, `ExecReload`) |
| Cron entries | a file named `crontab` or `anacrontab`, or under `cron.d`, `cron.hourly`, `cron.daily`, `cron.weekly`, `cron.monthly` or `crontabs`; an `@reboot`-style line |
| Not a plain file | a symbolic link, device, pipe or socket; a setuid or setgid file |
| Unreadable | a file or directory that cannot be read cannot be shown to be data; a directory whose listing fails part-way is refused, since its remaining entries were not checked |

## 3. What is refused (`--kind postgres`)

`<PATH>` is a `pg_dump` archive in custom format (`pg_dump -Fc`, a file) or directory format (a directory
holding `toc.dat`). Anything else, a plain SQL dump included, is refused before anything runs: a plain dump
is SQL, and SQL can do anything when it is loaded. `pg_restore` must be on `PATH`; an archive it cannot
list, or whose script it cannot write, is refused. The check makes two passes, both with `pg_restore`
and no database, so nothing in the archive runs.

**The table of contents** (`pg_restore --list`). Each entry is judged by its type:

| Entry types | Outcome |
|---|---|
| `TABLE`, `TABLE DATA`, `SEQUENCE`, `SEQUENCE OWNED BY`, `SEQUENCE SET`, `CONSTRAINT`, `FK CONSTRAINT`, `INDEX`, `DEFAULT`, `SCHEMA`, `TYPE`, `DOMAIN`, `COMMENT`, and the `ENCODING`, `STDSTRINGS` and `SEARCHPATH` settings | pass to the second pass |
| everything else: `FUNCTION`, `PROCEDURE`, `AGGREGATE`, `TRIGGER`, `EVENT TRIGGER`, `RULE`, `POLICY`, `ACL`, `DEFAULT ACL`, `EXTENSION`, `VIEW`, `MATERIALIZED VIEW`, `TABLE ATTACH`, `INDEX ATTACH`, foreign tables and servers, publications, subscriptions, large objects | refused, named `<TYPE> <schema>.<name>` |
| `TABLE` or `TABLE DATA` of an identity table: `identities`, `identity_credentials` (Kratos), `users`, `peers`, `setup_keys` (NetBird), `hydra_client`, `hydra_jwk`, `hydra_oauth2_trusted_jwt_bearer_issuer` (Hydra), `slots`, `slot_leaves` (the portal registry), and goat's `goat_revocations` ledger | refused: identity returns only through the comb, and an old revocation ledger could undo revocations made since. Matched by table name in any schema, so an application table with one of these names is refused too |

**The script** (`pg_restore --no-owner --no-privileges <PATH>`, read as it streams). The labels above
come from the archive too, and `pg_restore` runs each entry's SQL whatever its label says; an honest
entry's SQL can also hold expressions that run as rows load (a `CHECK`, a column default, an index
expression). So the SQL itself is checked, statement by statement, with string literals emptied and
quoted identifiers masked first so neither can hide or fake a word:

| Rule | Refused |
|---|---|
| Only the statements `pg_dump` writes for tables and their rows: `CREATE SCHEMA`, `CREATE TABLE`, `CREATE SEQUENCE`, `ALTER SEQUENCE … OWNED BY`, `ALTER TABLE … ALTER COLUMN … SET DEFAULT`, `ALTER TABLE … ADD CONSTRAINT` with `PRIMARY KEY`, `UNIQUE` or `FOREIGN KEY`, `CREATE [UNIQUE] INDEX`, `COMMENT ON`, `CREATE TYPE`, `CREATE DOMAIN`, `COPY … FROM stdin`, `pg_catalog.setval`, exactly `pg_dump`'s `set_config('search_path', '', false)`, and `SET` of the session settings `pg_dump` writes, with `standard_conforming_strings` only `on` | any other statement: functions, triggers, grants, `COPY … PROGRAM` or from a file, `DO`, a `SELECT` of anything else, an `ATTACH PARTITION` |
| No expression that runs code | `CHECK`, `GENERATED`, `PROGRAM`, and any call (a name before `(`, with or without space) other than `nextval`, `now` and `gen_random_uuid` (unqualified or in `pg_catalog`) or a type modifier such as `numeric(10,2)`. A column list after `REFERENCES` is not a call |
| Nothing that could make the check and the server read the script differently | a dollar-quoted body; an `E'…'` string; a backslash inside a string; a `/* */` comment; `standard_conforming_strings` set to anything but `on`; a script that ends inside a statement, a string or `COPY` rows |

`COPY` rows are data and are not read. A table with a `CHECK` constraint, a generated column or an
expression index is refused even when `pg_dump` wrote it honestly: its definition runs code, so its data
comes back by recreating that table from the release's own schema and loading only the rows.

**Loading.** Each restore design that loads a checked archive does so with `pg_restore --no-owner
--no-privileges` as a role that is not a superuser and holds none of `pg_read_server_files`,
`pg_write_server_files` and `pg_execute_server_program`, so a gap in the check above cannot reach the
server's files or programs. That rule is designed, not built: no restore design calls the check yet (§6).

## 4. Result and exit

Nothing refused: exit 0, and one row saying how many files and bytes were checked. Anything refused:
GB-674 (exit 1), whose message counts the refused paths and the files read and names each refused path; at a terminal each refused path and its reason
print as a table first. A `<PATH>` that does not exist is a usage error (GB-242).

## 5. The record

`--json` prints one object in canonical bytes (RFC 8785) on stdout, for the import's validation record.

| Field | Value |
|---|---|
| `schema` | `goat-restore-check/v1` |
| `kind` | `files` or `postgres` |
| `files`, `bytes` | how many regular files were read, and their total size on disk (for `postgres`, the archive) |
| `refused` | each refused entry in walk order, `{path, why}`; a path refused for two reasons appears twice |
| `passed` | `true` only when `refused` is empty |

## 6. What is designed, not built

- **A pgBackRest backup.** A physical backup can be checked only after a restore into a scratch
  instance, where a logical dump of it is taken and checked as in §3.
- **The calls**: each restore design runs the check on its staged restore before loading it in eviction
  mode, and the import writes each `goat-restore-check/v1` object into its validation record. In hygiene
  mode restores run as their own designs say.
