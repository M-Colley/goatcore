# Staged delivery

How goat changes a running goatnet: one driver, numbered idempotent phases,
gates that fail closed. Other design documents cite this pattern by name
(`mesh-change-control.md`, the goatnet stand-up).

## The pattern

- **One driver.** A change reaches a goatnet through one command that owns its
  phases, not through a list of steps a person strings together.
- **Numbered, idempotent phases.** Each phase can be run again; a phase that is
  already done reports so and changes nothing.
- **Gates fail closed.** A phase starts only when its preconditions are read and
  true. An unreadable precondition is a refusal, never a pass.

## Live data migrations

Every live data migration ships with four things, and may not run on a
production goatnet or its preproduction goatnet until all four exist:

1. **Backup before each step.** The driver takes the backups itself, verifies
   them (read back, checksummed where they are copied), records where each
   lives, and refuses the step without them.
2. **Rollback per phase.** Each phase has a scripted rollback command, and the
   point after which rollback becomes a restore is marked and needs an explicit
   flag.
3. **Detection.** The signals that a step has gone wrong are gates in the
   driver: a failing one stops the run and prints the rollback command.
4. **A drilled restore.** The migration, each rollback and one point-in-time
   restore are run on a development goatnet first. The measured recovery time
   and data lost are recorded, and the driver refuses any other goatnet until
   that record exists.

The first migration built to this rule is the admin-stores move
([ADR 1296](../adr/1296-admin-stores-share-one-database-one-schema-each.md),
`ops/postgres/admin-stores-merge/`).
