---
heading: For someone deploying
title: "Fixed: a long list of trunk commits no longer cuts off the fresh-source refusal or refuses a branch"
---

The fresh-source check (`ops/scripts/fresh-source.sh`, run by `deploy`,
`preflight`, `rollback` and the scripts before the first host) lists the first
ten commits a checkout lacks, or the first five a branch carries. When the list
was longer than the pipe could take at once, the script could stop while
printing it: a checkout behind the trunk was refused without its count line
and its `fix:` command, so goatbuilder printed a generic fix, and a branch far
ahead of the trunk was refused when it should have run with a warning. The
list is now cut without stopping the script, so both reach their last line.
