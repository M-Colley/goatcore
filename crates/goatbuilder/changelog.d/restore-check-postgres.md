---
heading: For someone deploying
title: Added: goatbuilder restore-check --kind postgres, the data-only check on a pg_dump archive
---

`goatbuilder restore-check <archive> --kind postgres` checks a Postgres restore before an eviction rebuild loads it (ADR 1319 decision 9). The archive must be a `pg_dump` custom-format file or directory-format dump; a plain SQL dump is refused. It is read with `pg_restore` and no database, so nothing in it runs. Every table-of-contents entry that is not a table, its rows or its shape is refused (functions, triggers, grants, extensions, views and the like), as is every row of an identity table (Kratos, NetBird, Hydra, the portal registry and goat's revocation ledger). The archive's script is then checked statement by statement: only the statements `pg_dump` writes for tables and their rows pass, and a `CHECK`, a generated column or a call to any function but `nextval`, `now` or `gen_random_uuid` is refused, since it would run as the restore loads. Refusals are GB-674. Checking a pgBackRest backup is designed, not built. Design: `docs/design/phoenix-restore-check.md` §3.
