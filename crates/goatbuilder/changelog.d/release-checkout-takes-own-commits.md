---
heading: For someone deploying
title: "Fixed: a commit of your own on the release checkout no longer makes every run refuse as behind main"
---

On a checkout of the release tag `goatbuilder/v<version>`, committing a
site's own change (the SPIRE bundle endpoint in
`ops/ansible/group_vars/<name>_hosts/spire.yml`, as the federation page's
step 3 says) moved HEAD off the tag, and the release binary then refused
every real run with GB-064, behind `origin/main`, with the fix of rebasing
onto main. A checkout whose HEAD is the release tag's commit with only its
own commits on top is now judged against the tag: `standup`, `join-node`,
`deploy`, `rollback` and `federate` run, warn naming the commits on top, and
pin the tag's commit for every play; doctor's checkout row passes the same
checkout, on a detached HEAD or a branch of your own. At or on top of the
tag, only the site's own config may differ from it (group_vars, the goatlite,
door, mesh and peering inventories, the NetBird ACL files, `lite-pins.yaml`,
and the `goatnets:` rows and `deviations:` of `fleet-pins.yaml`), committed
or not; any other file under `ops/ansible` or `ops/pins`, such as an edited
role, is refused with GB-064 naming it, with the fix
`git checkout goatbuilder/v<version> -- <files>`. A checkout whose commits
past the tag are on `origin/main`, or whose history does not hold the tag,
is judged against `origin/main` as before.
(#2800)
