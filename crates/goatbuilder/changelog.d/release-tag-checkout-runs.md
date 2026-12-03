---
heading: For someone deploying
title: "Fixed: a checkout at goatbuilder's own release tag passes doctor and runs"
---

A checkout of goatcore exactly at the release tag of the goatbuilder that runs
it (`goatbuilder/v<its version>`, a shallow clone of the tag or a full clone
checked out at it) is the release that goatbuilder is. `goatbuilder doctor`
refused it as a detached HEAD, and a real run's fresh-source check refused it
as behind origin/main (GB-064), or, from a shallow clone, as having no main to
judge against (GB-065). Now doctor's checkout row passes on that tag, and the
fresh-source check of `deploy`, `rollback`, `standup` and `join-node` judges the
checkout against the tag on the trunk remote in place of main. With `--offline`,
the local tag must be an annotated tag, on the cached main when one exists, at a
commit whose goatbuilder version is the tag's; an annotated tag of that name made
locally on a main commit at that version is trusted offline, while online the
remote's tag decides. An assembled tree, and a checkout whose fresh-source check
predates this release (including one at an earlier release tag), are run exactly
as before. Any other detached HEAD or tag is refused as before, and the GB-064 and
GB-065 refusals name both checkouts a run may go from: exactly at the release
tag of this goatbuilder, or current with main.

`goatbuilder join-node` now runs the fresh-source check once before its first
play and pins the trunk it judged on every play, as `standup` does, so a merge
that lands while a node joins no longer stops it partway, and a dry run names
the check.
