---
heading: For someone deploying
title: Fixed: a release checkout on main with the site's own commits runs past the playbook preflight
---

A checkout cloned from `main` while `main` was the release tag's commit, with
the site's own commit on top (the federation page's SPIRE lines), passed
goatbuilder's fresh-source check against the tag, and then every play stopped
in `ansible-preflight.sh` with "local main has diverged" (X-ANSIBLE-005), whose
fix, `git pull --ff-only`, does nothing for a checkout that is ahead. When the
trunk commit a play is judged against is an annotated `goatbuilder/v*` tag's
commit, the preflight now asks fresh-source whether the checkout is at or on
top of that tag (`fresh-source.sh --release-tag <tag> --release-only`): such a
checkout runs, on `main` as on a detached HEAD, and an edited role on it is
refused with GB-064. Any other checkout on `main` ahead of the trunk is still
refused, and the refusal and X-ANSIBLE-005 now give the fix for that case:
move the commits to a branch of their own and put `main` back on the trunk.
(#2824)
