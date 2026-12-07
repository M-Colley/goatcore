---
heading: For someone deploying
title: "Added: phase 13 installs scapegoat on a scapegoat machine, where the goatnet opts in"
---

The public pins carry an opt-in row `scapegoat` at scapegoat-v0.1.0, whose SHA256SUMS
is keyless-signed by scapegoat's release workflow. A goatnet that lists it under
`opt_in:` gets it on its scapegoat machines' groups, and join-node phase 13 runs
`ops/ansible/scapegoat-deploy.yml` there: it writes the machine's host_vars
`scapegoat_toml` to `/etc/scapegoat/scapegoat.toml` and runs the verified archive's own
`deploy/install.sh`. A second run with nothing changed restarts nothing; a changed
`scapegoat_toml` restarts the service. A machine with no `scapegoat_toml` is refused
before anything is installed (GB-604). (#2449)
