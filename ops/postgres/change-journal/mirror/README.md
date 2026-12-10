# pg-change-journal

A compacted change journal for PostgreSQL logical replication: a site that was
disconnected for longer than its replication slot could hold catches up from
the latest version of each changed row, with its original commit time and
origin, instead of being copied again from scratch.

This repository is a mirror. The component is developed in the goatcore
repository, under `ops/postgres/change-journal/`, and its decision record is
goatcore's ADR 1290.

## Branches

| Branch | Holds | Updated by |
|---|---|---|
| `main` | The component's tree, as in goatcore's `ops/postgres/change-journal/` | A pull request the mirror workflow opens and merges once the organisation's required checks pass |
| `goatcore-history` | The component's full history, split from goatcore | The mirror workflow, pushed with a lease |

`.github/workflows/mirror-from-goatcore.yml` runs hourly and on demand. It
reads the public goatcore and writes this repository with a short-lived
installation token of the GitHub App `goat-change-journal-mirror`, installed on
this repository only. The App's ID is the repository variable `MIRROR_APP_ID`
and its private key the repository secret `MIRROR_APP_PRIVATE_KEY`. The App
needs three repository permissions, each Read and write: Contents, Pull requests
(the sync to `main` is a pull request) and Workflows (the tree carries this
workflow).

The mirror's files carry goatcore's contents but not its file modes: the commit
API the workflow writes through cannot set the executable bit, so run
`install.sh`, `tests/run.sh` and `mirror/bootstrap.sh` with `bash` from a mirror
checkout. The sync compares contents path by path, never tree hashes.

## The App's key

The private key lives only in the secret `MIRROR_APP_PRIVATE_KEY`; no copy is
kept on any machine. To rotate it: create a new private key in the App's
settings, set the secret to it, run the workflow once to see it work, then
delete the old key in the App's settings. If a key may have leaked, delete it
first; the workflow fails visibly until the secret holds a new one.

## Changing the workflow

The workflow is part of the component. Change it in goatcore; the next sync
brings it to `main` with everything else.

## Publishing

Publishing is a change of this repository's visibility: `main` already carries
the code.
